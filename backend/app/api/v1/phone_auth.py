"""Телефон (обратный Flash Call, §20): SPI-интерфейс, профиль, вебхук Plusofon.

Три группы:
- internal_router — ВЕРХНИЙ уровень FastAPI (вне /api/v1): пути /api/verify/*
  захардкожены в VerificationClient SPI; KC → backend по docker-сети,
  наружу не публикуются (nginx проксирует только /chat/api/v1/). X-Api-Key.
- router (v1): /users/me/phone/* (профиль), /phone/webhook (Plusofon),
  /phone/dev/simulate (только MOCK).
"""

import json
import logging
import secrets
import urllib.parse
from datetime import UTC, datetime
from typing import Annotated, Any

from app.api.deps import UserDep
from app.core.config import get_settings
from app.db.session import get_db
from app.models.phone_verification import PhoneVerification
from app.models.user import User as UserModel
from app.schemas.phone import (
    PhoneBindIn,
    PhoneVerifyStartIn,
    PhoneVerifyStartOut,
    PhoneVerifyStatusOut,
    RegisterPhoneCompleteIn,
    RegisterPhoneStartIn,
    SimulateIn,
    SpiStartIn,
    SpiStartOut,
    SpiStatusOut,
)
from app.schemas.user import MeOut, RegisterPhoneCompleteOut
from app.services import phone_register, phone_verify
from app.services.phone_verify import (
    STATUS_PENDING,
    _require_kc_admin_secret,
    format_call_number,
    get_for_user,
    mark_verified,
    normalize_phone,
    start_verification,
    status_of,
)
from app.services.server_info import require_join_code
from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger("vibe.phone")

router = APIRouter(tags=["users"])
internal_router = APIRouter(tags=["internal"])

DbDep = Annotated[AsyncSession, Depends(get_db)]


async def require_verify_api_key(
    x_api_key: Annotated[str | None, Header(alias="X-Api-Key")] = None,
) -> None:
    """Общий секрет SPI↔бэкенд (APP_PHONE_VERIFY_API_KEY, §20.6). Constant-time."""
    expected = get_settings().phone_verify_api_key
    if not expected:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "phone auth is not configured")
    if not x_api_key or not secrets.compare_digest(x_api_key, expected):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "invalid api key")


def _phone_auth_configured() -> None:
    """503, если ни FC-токен, ни MOCK не настроены (как регистрация без Admin-секрета)."""
    s = get_settings()
    if not s.phone_mock and not s.plusofon_fc_account_token:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "phone auth is not configured")


# --- SPI-интерфейс (верхний уровень, X-Api-Key) ---


@internal_router.post("/api/verify/start", response_model=SpiStartOut)
async def spi_start(
    body: SpiStartIn, db: DbDep, _: None = Depends(require_verify_api_key)
) -> SpiStartOut:
    """Начать верификацию (вход по телефону): SPI вызывает при автостарте/форме.

    Reuse (§20.8): если номер недавно верифицирован звонком (регистрация по
    номеру или привязка в профиле), возвращаем ЭТУ верификацию без нового
    звонка — proof-of-possession свежий, лишние траты баланса не нужны.
    """
    _phone_auth_configured()
    phone = phone_verify.normalize_phone(body.phone)
    recent = await phone_verify.recent_verified_by_phone(db, phone)
    if recent is not None:
        return SpiStartOut(
            verification_id=recent.id,
            call_number=format_call_number(recent.call_number),
            ttl=int((recent.expires_at - recent.created_at).total_seconds()),
            mock=bool(get_settings().phone_mock),
        )
    v = await start_verification(db, phone_raw=phone, user_id=None, session_ref=body.session_ref)
    return SpiStartOut(
        verification_id=v.id,
        call_number=format_call_number(v.call_number),
        ttl=int((v.expires_at - v.created_at).total_seconds()),
        mock=bool(get_settings().phone_mock),
    )


@internal_router.get("/api/verify/{verification_id}/status", response_model=SpiStatusOut)
async def spi_status(
    verification_id: str, db: DbDep, _: None = Depends(require_verify_api_key)
) -> SpiStatusOut:
    v = await db.get(PhoneVerification, verification_id)
    if v is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "verification not found")
    st = status_of(v)
    return SpiStatusOut(
        verification_id=v.id,
        status=st,
        phone_masked=phone_verify.mask_phone(v.phone),
        ttl_left=phone_verify.ttl_left_of(v),
    )


@internal_router.post("/api/otp/consume")
async def otp_consume(
    body: dict[str, Any], _: None = Depends(require_verify_api_key)
) -> dict[str, Any]:
    """Потребление одноразового OTP телефонного входа (§21.3): GETDEL — код
    живёт один вызов. SPI phone-direct-auth ищет пользователя по phoneNumber
    из ответа. 404 — кода нет (истёк/уже использован)."""
    code = str(body.get("code", ""))
    if not code:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "code is required")
    from app.core import valkey as valkey_core

    raw = await valkey_core.get_valkey().getdel(f"phone-login:{code}")
    if not raw:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "otp not found or already consumed")
    parsed: dict[str, Any] = json.loads(raw)
    return parsed


# --- Профиль: привязка/отвязка номера ---


@router.post("/users/me/phone/verify", response_model=PhoneVerifyStartOut)
async def start_phone_bind(body: PhoneVerifyStartIn, me: UserDep, db: DbDep) -> PhoneVerifyStartOut:
    """Начать привязку номера (§20.2): верификация принадлежит текущему юзеру."""
    _phone_auth_configured()
    v = await start_verification(db, phone_raw=body.phone, user_id=me.id)
    return PhoneVerifyStartOut(
        verification_id=v.id,
        call_number=format_call_number(v.call_number),
        ttl=int((v.expires_at - v.created_at).total_seconds()),
    )


@router.get("/users/me/phone/verify/{verification_id}", response_model=PhoneVerifyStatusOut)
async def phone_bind_status(verification_id: str, me: UserDep, db: DbDep) -> PhoneVerifyStatusOut:
    v = await get_for_user(db, verification_id, me.id)
    st = status_of(v)
    return PhoneVerifyStatusOut(
        verification_id=v.id,
        status=st,
        call_number=format_call_number(v.call_number),
        ttl_left=phone_verify.ttl_left_of(v),
    )


@router.post("/users/me/phone/bind", response_model=MeOut)
async def bind_phone(body: PhoneBindIn, me: UserDep, db: DbDep) -> MeOut:
    """Привязать verified-номер: users.phone + KC-атрибут phoneNumber (§20.5)."""
    updated = await phone_verify.bind_phone(db, me, body.verification_id)
    return MeOut.model_validate(updated)


@router.delete("/users/me/phone", response_model=MeOut)
async def unbind_phone(me: UserDep, db: DbDep) -> MeOut:
    updated = await phone_verify.unbind_phone(db, me)
    return MeOut.model_validate(updated)


# --- Регистрация по номеру (§20.8): правила доступа как у /auth/register ---


@router.post(
    "/auth/register/phone/start",
    response_model=PhoneVerifyStartOut,
    status_code=201,
    dependencies=[Depends(require_join_code)],
)
async def register_phone_start(body: RegisterPhoneStartIn, db: DbDep) -> PhoneVerifyStartOut:
    """Старт регистрации по номеру: проверка инвайта ДО звонка → верификация."""
    _phone_auth_configured()
    phone = phone_verify.normalize_phone(body.phone)
    if (await db.scalars(select(UserModel).where(UserModel.phone == phone))).first() is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "phone already registered")
    await phone_register.check_invite_pre_start(
        db,
        invite_code=body.invite_code,
        open_registration=get_settings().open_registration,
    )
    _require_kc_admin_secret()
    v = await start_verification(db, phone_raw=phone, user_id=None)
    return PhoneVerifyStartOut(
        verification_id=v.id,
        call_number=format_call_number(v.call_number),
        ttl=int((v.expires_at - v.created_at).total_seconds()),
    )


@router.get(
    "/auth/register/phone/status/{verification_id}",
    response_model=PhoneVerifyStatusOut,
    dependencies=[Depends(require_join_code)],
)
async def register_phone_status(verification_id: str, db: DbDep) -> PhoneVerifyStatusOut:
    """Статус верификации при регистрации по номеру (§20.8, без аутентификации).

    verification_id — секрет (uuid4): раскрывает только статус/номер звонка,
    логин по нему невозможен (номер должен совпасть с атрибутом аккаунта).
    """
    v = await db.get(PhoneVerification, verification_id)
    if v is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "verification not found")
    st = status_of(v)
    ttl_left = (
        max(0, int((v.expires_at - datetime.now(UTC)).total_seconds())) if st != "expired" else 0
    )
    return PhoneVerifyStatusOut(
        verification_id=v.id,
        status=st,
        call_number=format_call_number(v.call_number),
        ttl_left=ttl_left,
    )


@router.post(
    "/auth/register/phone/complete",
    response_model=RegisterPhoneCompleteOut,
    status_code=201,
    dependencies=[Depends(require_join_code)],
)
async def register_phone_complete(
    body: RegisterPhoneCompleteIn, db: DbDep
) -> RegisterPhoneCompleteOut:
    """Создание аккаунта по verified-верификации (без пароля, §20.8).

    Инвайт потребляется атомарно здесь; KC-аккаунт без пароля с атрибутом
    phoneNumber; локальный пользователь с phone + keycloak_sub. Автовход —
    на фронтенде (frontend-phone, reuse верификации — без второго звонка).
    """
    _phone_auth_configured()
    _require_kc_admin_secret()
    user = await phone_register.register_by_phone(
        db,
        verification_id=body.verification_id,
        display_name=body.display_name,
        invite_code=body.invite_code,
        open_registration=get_settings().open_registration,
    )
    return RegisterPhoneCompleteOut(
        id=user.id, username=user.username, display_name=user.display_name, phone=user.phone or ""
    )


# --- Вебхук Plusofon (публичный, без аутентификации) ---


def _webhook_ip_allowed(request: Request) -> bool:
    """IP-allowlist (§20.3): источник — X-Forwarded-For за системным nginx.

    Первый элемент XFF — реальный клиент с точки зрения nginx; сам nginx
    находится в доверенной сети (127.0.0.1/docker), его IP не подделать.
    """
    allowed = {
        ip.strip() for ip in get_settings().phone_webhook_allowed_ips.split(",") if ip.strip()
    }
    xff = request.headers.get("x-forwarded-for", "")
    ip = xff.split(",")[0].strip() if xff else (request.client.host if request.client else "")
    return ip in allowed


def _parse_webhook_fields(raw: bytes, content_type: str) -> dict[str, Any]:
    """Plusofon присылает JSON {phone, key}; формат может отличаться —
    принимаем JSON/form, ключ ищем по возможным именам полей (как в прототипе)."""
    fields: dict[str, Any] = {}
    if "form" in content_type:
        fields = {k: v[0] for k, v in urllib.parse.parse_qs(raw.decode("utf-8", "replace")).items()}
    else:
        try:
            parsed = json.loads(raw or b"{}")
            if isinstance(parsed, dict):
                fields = parsed
        except ValueError:
            fields = {
                k: v[0] for k, v in urllib.parse.parse_qs(raw.decode("utf-8", "replace")).items()
            }
    return fields


@router.post("/phone/webhook")
async def plusofon_webhook(request: Request, db: DbDep) -> dict[str, Any]:
    """Вебхук после звонка пользователя: pending→verified (one-time, §20.3).

    Харденинг: IP-allowlist; сверка номера звонившего с номером верификации
    (спуфинг caller ID не подтверждает чужой номер); повторные доставки
    того же ключа идемпотентны.
    """
    if not _webhook_ip_allowed(request):
        logger.warning("webhook from disallowed ip")
        return {"success": False, "message": "ip not allowed"}

    raw = await request.body()
    fields = _parse_webhook_fields(raw, request.headers.get("content-type", "?"))
    logger.info(
        "webhook: ctype=%s fields=%s",
        request.headers.get("content-type", "?"),
        list(fields.keys()),
    )

    key = next((fields[k] for k in ("key", "code", "pin", "hash", "token") if k in fields), None)
    if not key:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "webhook has no key field")

    v = (await db.scalars(select(PhoneVerification).where(PhoneVerification.key == key))).first()
    if v is None:
        logger.warning("webhook with unknown key=%s", str(key)[:6])
        raise HTTPException(status.HTTP_404_NOT_FOUND, "verification key not found")

    # Сверка номера звонившего (защита от спуфинга caller ID)
    webhook_phone = next(
        (fields[k] for k in ("phone", "msisdn", "cli", "ani") if k in fields), None
    )
    if webhook_phone:
        try:
            webhook_phone_norm = phone_verify.normalize_phone(str(webhook_phone))
        except HTTPException:
            webhook_phone_norm = None
        if webhook_phone_norm and webhook_phone_norm != v.phone:
            logger.warning(
                "webhook phone mismatch: expected=%s got=%s (key=%s)",
                phone_verify.mask_phone(v.phone),
                phone_verify.mask_phone(webhook_phone_norm or "?"),
                str(key)[:6],
            )
            raise HTTPException(
                status.HTTP_403_FORBIDDEN, "caller phone does not match verification"
            )
    else:
        logger.warning("webhook without phone field; accept by key only (key=%s)", str(key)[:6])

    if status_of(v) != STATUS_PENDING:
        # уже verified/expired — подтверждаем получение, ничего не меняем
        return {"success": True, "duplicate": True}

    await mark_verified(db, v)
    logger.info("verification completed: id=%s phone=%s", v.id, phone_verify.mask_phone(v.phone))
    return {"success": True}


# --- Dev: имитация звонка (только MOCK) ---


@router.post("/phone/dev/simulate")
async def simulate_call(
    body: SimulateIn, db: DbDep, _: None = Depends(require_verify_api_key)
) -> dict[str, Any]:
    """[только MOCK] Эквивалент вебхука без реального звонка (e2e-тесты, §20.3)."""
    s = get_settings()
    if not s.phone_mock:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "simulate is only available in MOCK mode")
    if body.verification_id:
        v: PhoneVerification | None = await db.get(PhoneVerification, body.verification_id)
    elif body.phone:
        stmt = phone_verify.latest_pending_by_phone(normalize_phone(body.phone))
        v = (await db.scalars(stmt)).first()
    else:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "verification_id or phone required"
        )
    if v is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "verification not found")
    if status_of(v) != STATUS_PENDING:
        raise HTTPException(status.HTTP_409_CONFLICT, f"verification is {status_of(v)}")
    await mark_verified(db, v)
    return {"success": True, "verification_id": v.id, "status": "verified"}
