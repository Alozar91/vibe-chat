"""Auth-брокер, роуты (§21): вход/refresh/logout — единственные публичные
точки аутентификации вместо KC-страниц и клиентского ROPC.

Rate-limit неуспешных попыток per-IP (10/мин, §19.5-паттерн) — поверх
встроенной brute-force защиты KC (не замена, а снижение шума).
"""

import json
import secrets
import threading
import time
from collections import deque
from datetime import UTC, datetime
from typing import Annotated, Any

from app.core import valkey as valkey_core
from app.core.config import get_settings
from app.db.session import get_db
from app.models.phone_verification import PhoneVerification
from app.models.user import User
from app.schemas.user import UserOut
from app.services import keycloak_auth as kc_auth
from app.services import phone_register
from app.services import phone_verify
from app.services.phone_verify import (
    STATUS_CONSUMED,
    STATUS_EXPIRED,
    STATUS_PENDING,
    STATUS_VERIFIED,
    format_call_number,
    mark_consumed,
    start_verification,
    status_of,
)
from app.services.server_info import require_join_code
from app.services.users import upsert_user_by_sub
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(tags=["auth"])

DbDep = Annotated[AsyncSession, Depends(get_db)]

_FAILURE_WINDOW = 60.0  # сек
_MAX_FAILURES = 10  # неуспешных логинов за окно с одного IP → 429
_failures: dict[str, deque[float]] = {}
_failures_lock = threading.Lock()


def reset_login_rate_limit() -> None:
    """Сброс состояния rate-limit'а (для тестов)."""
    with _failures_lock:
        _failures.clear()


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "?"


def _register_failure(request: Request) -> None:
    ip = _client_ip(request)
    now = time.monotonic()
    with _failures_lock:
        dq = _failures.get(ip)
        if dq is not None:
            while dq and now - dq[0] > _FAILURE_WINDOW:
                dq.popleft()
            if len(dq) >= _MAX_FAILURES:
                raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "too_many_requests")
        _failures.setdefault(ip, deque()).append(now)


def _clear_failures(request: Request) -> None:
    with _failures_lock:
        _failures.pop(_client_ip(request), None)


class LoginIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=255)
    password: str = Field(min_length=1, max_length=128)


class RefreshIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    refresh_token: str = Field(min_length=1, max_length=4096)


class TokenPairOut(BaseModel):
    """Токены KC (§21): те же JWT, что клиенты получали из KC напрямую."""

    access_token: str
    refresh_token: str
    token_type: str = "Bearer"
    expires_in: int
    # user возвращается при /auth/login (upsert по sub) — клиенту не нужен
    # второй запрос профиля
    user: UserOut | None = None


@router.post("/auth/login", response_model=TokenPairOut, dependencies=[Depends(require_join_code)])
async def login(body: LoginIn, db: DbDep, request: Request) -> TokenPairOut:
    """Вход по логину/паролю (§21.2): ROPC сервер-сайд, клиент не видит KC.

    401 — неверные логин/пароль; 403 — аккаунт не активирован/отключён;
    429 — слишком много неуспешных попыток с IP; 502 — KC недоступен;
    503 — брокер не настроен (secret пуст).
    """
    try:
        tokens = await kc_auth.login_with_password(body.username, body.password)
    except HTTPException:
        _register_failure(request)
        raise
    _clear_failures(request)

    claims = kc_auth.decode_unverified(tokens["access_token"])
    user = await upsert_user_by_sub(
        db, sub=claims["sub"], preferred_username=claims.get("preferred_username", "")
    )
    if not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "account disabled")
    return TokenPairOut(
        access_token=tokens["access_token"],
        refresh_token=tokens["refresh_token"],
        expires_in=int(tokens["expires_in"]),
        user=UserOut.model_validate(user),
    )


@router.post(
    "/auth/refresh", response_model=TokenPairOut, dependencies=[Depends(require_join_code)]
)
async def refresh(body: RefreshIn) -> TokenPairOut:
    """Обновление пары токенов (§21.2): прокси refresh grant'а. 401 — невалидный."""
    tokens = await kc_auth.refresh_token(body.refresh_token)
    return TokenPairOut(
        access_token=tokens["access_token"],
        refresh_token=tokens["refresh_token"],
        expires_in=int(tokens["expires_in"]),
    )


@router.post("/auth/logout", status_code=204, dependencies=[Depends(require_join_code)])
async def logout(body: RefreshIn) -> None:
    """Выход (§21.2): revoke refresh-токена в KC. Best-effort — 204 всегда."""
    await kc_auth.revoke_refresh(body.refresh_token)


# --- Вход по номеру телефона (§21.3): обратный Flash Call без KC-страниц ---


class PhoneStartIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phone: str = Field(min_length=6, max_length=32)


class PhoneStartOut(BaseModel):
    verification_id: str
    call_number: str  # номер, на который пользователь звонит со своего телефона
    ttl: int
    mock: bool = False  # MOCK-режим: /auth/phone/simulate вместо реального звонка
    # аккаунта с номером нет — после звонка он будет создан автоматически
    # (только при открытой регистрации; иначе start → 403 registration_closed)
    will_register: bool = False


class PhoneStatusOut(BaseModel):
    verification_id: str
    status: str
    call_number: str
    ttl_left: int


class PhoneCompleteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verification_id: str = Field(min_length=8, max_length=64)


class PhoneSimulateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verification_id: str = Field(min_length=8, max_length=64)


_OTP_TTL = 60  # сек жизни одноразового кода (SPI потребляет через /api/otp/consume)


def _otp_key(code: str) -> str:
    return f"phone-login:{code}"


@router.post(
    "/auth/phone/start",
    response_model=PhoneStartOut,
    status_code=201,
    dependencies=[Depends(require_join_code)],
)
async def phone_login_start(body: PhoneStartIn, db: DbDep) -> PhoneStartOut:
    """Начать вход по номеру (§21.3): verified-верификация → вход/автосоздание.

    Аккаунт есть → вход. Аккаунта нет → при открытой регистрации он создаётся
    автоматически на complete (исходящий звонок доказывает владение номером);
    при закрытой — 403 registration_closed (регистрация по номеру остаётся
    через /auth/register/phone/* с инвайтом). 429 — rate-limit на номер;
    503 — phone auth не настроен.
    """
    get_settings()  # noqa: F841 — конфиг читается в сервисах
    phone = phone_verify.normalize_phone(body.phone)
    user = (await db.scalars(select(User).where(User.phone == phone))).first()
    will_register = user is None or not user.is_active
    if will_register and not get_settings().open_registration:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "registration_closed")
    # reuse (§20.8-семантика): недавно верифицированный номер (регистрация/привязка
    # или прошлый вход в reuse-окне) — звонок не повторяем, proof-of-possession свежий
    recent = await phone_verify.recent_verified_by_phone(db, phone)
    if recent is None:
        recent = await start_verification(db, phone_raw=phone, user_id=None)
    return PhoneStartOut(
        verification_id=recent.id,
        call_number=format_call_number(recent.call_number),
        ttl=int((recent.expires_at - recent.created_at).total_seconds()),
        mock=bool(get_settings().phone_mock),
        will_register=will_register,
    )


@router.get(
    "/auth/phone/status/{verification_id}",
    response_model=PhoneStatusOut,
    dependencies=[Depends(require_join_code)],
)
async def phone_login_status(verification_id: str, db: DbDep) -> PhoneStatusOut:
    """Статус верификации входа (poll клиента, ~3 с): pending/verified/expired."""
    v = await db.get(PhoneVerification, verification_id)
    if v is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "verification not found")
    st = status_of(v)
    now = datetime.now(UTC)
    ttl_left = (
        max(0, int((v.expires_at.replace(tzinfo=now.tzinfo) - now).total_seconds()))
        if st not in ("expired", "consumed")
        else 0
    )
    return PhoneStatusOut(
        verification_id=v.id,
        status=st,
        call_number=format_call_number(v.call_number),
        ttl_left=ttl_left,
    )


@router.post("/auth/phone/simulate", dependencies=[Depends(require_join_code)])
async def phone_login_simulate(body: PhoneSimulateIn, db: DbDep) -> dict[str, Any]:
    """[только MOCK, §21.3] Имитация звонка пользователя для клиента: в MOCK-режиме
    кнопка «Симулировать звонок» в UI поднимает статус verified (эквивалент вебхука).
    В проде (PHONE_MOCK=false) путь 404 — притворяется, что не существует."""
    if not get_settings().phone_mock:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "not found")
    v = await db.get(PhoneVerification, body.verification_id)
    if v is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "verification not found")
    duplicate = not await phone_verify.mark_verified(db, v)
    return {"success": True, "duplicate": duplicate}


@router.post(
    "/auth/phone/complete", response_model=TokenPairOut, dependencies=[Depends(require_join_code)]
)
async def phone_login_complete(body: PhoneCompleteIn, db: DbDep) -> TokenPairOut:
    """Завершить вход по номеру (§21.3): verified-верификация → одноразовый
    OTP → KC direct grant (backend-phone, SPI phone-direct-auth потребляет код
    через /api/otp/consume и находит пользователя по phoneNumber) → токены.

    Аккаунта с номером нет → автосоздание (только открытая регистрация, §21.3);
    гонка (номер заняли в ожидании звонка) → вход как владелец номера.

    404 — верификация/аккаунт не найден; 409 — звонок ещё не совершён;
    410 — истекла/уже использована; 502 — KC недоступен.
    """
    v = await db.get(PhoneVerification, body.verification_id)
    if v is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "verification not found")
    st = status_of(v)
    if st == STATUS_PENDING:
        raise HTTPException(status.HTTP_409_CONFLICT, "verification pending: call the number first")
    if st in (STATUS_EXPIRED, STATUS_CONSUMED):
        raise HTTPException(status.HTTP_410_GONE, "verification expired or already used")
    if st != STATUS_VERIFIED:  # pragma: no cover — defensive
        raise HTTPException(status.HTTP_410_GONE, "verification expired or already used")

    user = (await db.scalars(select(User).where(User.phone == v.phone))).first()
    if user is None or not user.is_active:
        # Автосоздание (§21.3): номера нет в системе, но звонок с него доказал
        # владение — регистрируем аккаунт без пароля (§20.8-механика, без инвайта —
        # только при открытой регистрации; иначе start уже отдал бы 403).
        if not get_settings().open_registration:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "no account with this phone")
        if not get_settings().keycloak_admin_client_secret:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, "phone registration is not configured"
            )
        try:
            user = await phone_register.register_by_phone(
                db,
                verification_id=v.id,
                display_name=None,
                invite_code=None,
                open_registration=True,
            )
        except HTTPException as e:
            if e.status_code != 409:
                raise
            # гонка: номер зарегистрировали, пока ждали звонка, — владелец тот же:
            # входим как него
            user = (await db.scalars(select(User).where(User.phone == v.phone))).first()
            if user is None:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "no account with this phone") from e

    # Одноразовый OTP: SPI потребляет его GETDEL'ом (§21.3); KC-сбой → код
    # живёт до TTL — повторный complete на этой же верификации сработает
    code = secrets.token_urlsafe(24)
    payload = json.dumps({"sub": user.keycloak_sub, "username": user.username, "phone": v.phone})
    await valkey_core.get_valkey().set(_otp_key(code), payload, ex=_OTP_TTL)
    try:
        tokens = await kc_auth.login_phone_direct(user.username, code)
    except HTTPException:
        # код остаётся в Valkey — повторная попытка возможна до TTL
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "phone login failed, try again") from None
    await mark_consumed(db, v)

    claims = kc_auth.decode_unverified(tokens["access_token"])
    db_user = await upsert_user_by_sub(
        db, sub=claims["sub"], preferred_username=claims.get("preferred_username", "")
    )
    return TokenPairOut(
        access_token=tokens["access_token"],
        refresh_token=tokens["refresh_token"],
        expires_in=int(tokens["expires_in"]),
        user=UserOut.model_validate(db_user),
    )
