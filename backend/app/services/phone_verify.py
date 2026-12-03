"""Телефон (обратный Flash Call): верификации, привязка, статусы (§20 концепции).

Потоки:
- Привязка (профиль): POST /users/me/phone/verify → звонок → вебхук → bind.
- Вход: SPI KC (флоу phone-browser) ходит в /api/verify/start|status (X-Api-Key),
  находит пользователя по KC-атрибуту phoneNumber; здесь только верификации.

Нормализация номера — ИДЕНТИЧНА SPI (PhoneCallAuthenticator.normalizePhone):
иначе SPI не найдёт пользователя по атрибуту. Канон: 11 цифр, ведущая 7.
"""

import logging
import secrets
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta

from app.core.config import get_settings
from app.models.phone_verification import PhoneVerification
from app.models.user import User
from app.services.plusofon import PlusofonClient, PlusofonError, get_plusofon
from fastapi import HTTPException, status
from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession


def _require_kc_admin_secret() -> None:
    """KC-атрибут phoneNumber — технический ключ входа (§20.5): без Admin API
    привязка не имеет смысла (SPI не найдёт пользователя) — 503 как у регистрации."""
    if not get_settings().keycloak_admin_client_secret:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "phone auth is not configured")


STATUS_PENDING = "pending"
STATUS_VERIFIED = "verified"
STATUS_EXPIRED = "expired"
STATUS_CONSUMED = "consumed"


def _aware(dt: datetime) -> datetime:
    """Naive → UTC (SQLite в тестах отдаёт naive; в prod PG — aware)."""
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt


logger = logging.getLogger("vibe.phone")


def normalize_phone(raw: str) -> str:
    """Канонический формат SPI: только цифры; 10 цифр → 7…, 8→7;
    строго 11 цифр с ведущей 7 (и значением ≥ 7e10, как в SPI)."""
    digits = "".join(ch for ch in (raw or "") if ch.isdigit())
    if len(digits) == 10:
        digits = "7" + digits
    if len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    if len(digits) != 11 or not digits.startswith("7"):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "invalid phone: expected 11 digits starting with 7",
        )
    try:
        if int(digits) < 70000000000:
            raise ValueError
    except ValueError as e:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "invalid phone: expected 11 digits starting with 7",
        ) from e
    return digits


def mask_phone(phone: str) -> str:
    """Маска для логов: 7*** *** 45-67 — без утечки номера в stdout."""
    if len(phone) < 6:
        return "***"
    return f"{phone[0]}***{phone[-4:]}"


def format_call_number(call_number: str) -> str:
    """Номер для показа пользователю: +7 (969) 999-59-35 / 8 800 XXX-XX-XX."""
    digits = "".join(ch for ch in call_number if ch.isdigit())
    if len(digits) == 11 and digits.startswith("7"):
        return f"+{digits[0]} ({digits[1:4]}) {digits[4:7]}-{digits[7:9]}-{digits[9:11]}"
    if len(digits) == 11:
        return f"{digits[0]} {digits[1:4]} {digits[4:7]}-{digits[7:9]}-{digits[9:11]}"
    return call_number


class RateLimiter:
    """In-memory лимитер (как в прототипе): не более n стартов на ключ за окно.

    Достаточно: злоупотребление = нагрузка на Plusofon-баланс; при нескольких
    инстансах лимит станет per-instance — приемлемо для MVP (§14).
    """

    def __init__(self, n: int, window_seconds: int) -> None:
        self._n = n
        self._window = window_seconds
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def check(self, key: str) -> None:
        now = time.time()
        with self._lock:
            hits = [t for t in self._hits.get(key, []) if now - t < self._window]
            if len(hits) >= self._n:
                raise HTTPException(
                    status.HTTP_429_TOO_MANY_REQUESTS,
                    "too many verification attempts, try later",
                )
            hits.append(now)
            self._hits[key] = hits


_rate_limiter = RateLimiter(
    get_settings().phone_rate_limit, get_settings().phone_rate_window_seconds
)


def get_rate_limiter() -> RateLimiter:
    return _rate_limiter


async def start_verification(
    db: AsyncSession,
    *,
    phone_raw: str,
    user_id: str | None = None,
    session_ref: str | None = None,
    plusofon: PlusofonClient | None = None,
) -> PhoneVerification:
    """Создать верификацию: rate-limit → Plusofon call-to-auth → строка в БД.

    user_id — владелец, начавший привязку в профиле (None для SPI-логина).
    """
    settings = get_settings()
    phone = normalize_phone(phone_raw)
    get_rate_limiter().check(phone)

    if settings.phone_mock:
        key, call_number = f"mock-{secrets.token_urlsafe(18)}", settings.phone_mock_call_number
    else:
        try:
            key, call_number = await (plusofon or get_plusofon()).call_to_auth(phone)
        except PlusofonError as e:
            logger.error("call-to-auth failed: %s", e)
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, "flash-call provider failed") from e

    now = datetime.now(UTC)
    v = PhoneVerification(
        id=uuid.uuid4().hex,
        key=key,
        phone=phone,
        user_id=user_id,
        session_ref=session_ref,
        call_number=call_number,
        status=STATUS_PENDING,
        created_at=now,
        expires_at=now + timedelta(seconds=settings.phone_call_ttl_seconds),
    )
    db.add(v)
    await db.commit()
    logger.info(
        "verification started: id=%s phone=%s user=%s mock=%s",
        v.id,
        mask_phone(phone),
        user_id,
        settings.phone_mock,
    )
    return v


def status_of(v: PhoneVerification, *, now: datetime | None = None) -> str:
    """Текущий статус с ленивым истечением TTL (pending и просроченный → expired)."""
    now_aware = _aware(now or datetime.now(UTC))
    if v.status == STATUS_PENDING and now_aware > _aware(v.expires_at):
        return STATUS_EXPIRED
    return v.status


def ttl_left_of(v: PhoneVerification, *, now: datetime | None = None) -> int:
    """Остаток TTL; для непENDING — 0."""
    if status_of(v, now=now) != STATUS_PENDING:
        return 0
    left = (_aware(v.expires_at) - _aware(now or datetime.now(UTC))).total_seconds()
    return max(0, int(left))


async def mark_verified(db: AsyncSession, v: PhoneVerification) -> bool:
    """One-time: pending → verified; verified/expired не перезаписываются."""
    if v.status != STATUS_PENDING:
        return False
    v.status = STATUS_VERIFIED
    v.verified_at = datetime.now(UTC)
    await db.commit()
    return True


async def mark_consumed(db: AsyncSession, v: PhoneVerification) -> None:
    """verified → consumed (§21.3): верификация одноразовая для входа —
    повторный complete с тем же id невозможен (verification_id уходит
    на клиент и мог быть скомпрометирован)."""
    if v.status == STATUS_VERIFIED:
        v.status = STATUS_CONSUMED
        await db.commit()


async def get_for_user(db: AsyncSession, verification_id: str, user_id: str) -> PhoneVerification:
    """Верификация, начатая этим пользователем (чужая/несуществующая — 404)."""
    v = await db.get(PhoneVerification, verification_id)
    if v is None or v.user_id != user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "verification not found")
    return v


def latest_pending_by_phone(phone: str) -> Select[PhoneVerification]:
    """SELECT последней pending-верификации номера (для simulate в MOCK)."""
    return (
        select(PhoneVerification)
        .where(PhoneVerification.phone == phone, PhoneVerification.status == STATUS_PENDING)
        .order_by(PhoneVerification.created_at.desc())
        .limit(1)
    )


async def recent_verified_by_phone(db: AsyncSession, phone: str) -> PhoneVerification | None:
    """Недавняя verified-верификация номера (§20.8 reuse).

    Если регистрация/привязка номера только что подтвердились звонком, вход
    по телефону может вернуть ЭТУ верификацию вместо нового звонка: звонок
    свежий, proof-of-possession уже есть. Не ограничиваем purpose: любой тип
    верифицируется звонком с самого номера, а логин всё равно ведёт в аккаунт,
    найденный SPI по атрибуту phoneNumber (кросс-юзерного эффекта нет).
    """
    cutoff = datetime.now(UTC) - timedelta(seconds=get_settings().phone_verify_reuse_seconds)
    stmt = (
        select(PhoneVerification)
        .where(
            PhoneVerification.phone == phone,
            PhoneVerification.status == STATUS_VERIFIED,
            PhoneVerification.verified_at >= cutoff,
        )
        .order_by(PhoneVerification.verified_at.desc())
        .limit(1)
    )
    return (await db.scalars(stmt)).first()


async def bind_phone(db: AsyncSession, me: User, verification_id: str) -> User:
    """Привязка verified-номера: users.phone + KC-атрибут phoneNumber.

    Порядок: проверка → занятость → запись полей → KC-атрибут → commit.
    KC-сбой → rollback (бинд не сохраняется), 502 — состояние согласовано:
    либо привязано везде, либо нигде (KC-атрибут — технический ключ входа, §20.5).
    """
    from app.services.keycloak_admin import KeycloakAdminClient

    v = await get_for_user(db, verification_id, me.id)
    if status_of(v) != STATUS_VERIFIED:
        raise HTTPException(status.HTTP_409_CONFLICT, f"verification is {status_of(v)}")
    phone = v.phone

    taken = (await db.scalars(select(User).where(User.phone == phone, User.id != me.id))).first()
    if taken is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "phone already bound to another user")

    if not me.keycloak_sub:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "account is not linked to Keycloak")

    prev_phone, prev_verified_at = me.phone, me.phone_verified_at
    me.phone = phone
    me.phone_verified_at = v.verified_at
    _require_kc_admin_secret()
    try:
        admin = KeycloakAdminClient.from_settings()
        await admin.update_user_attributes(me.keycloak_sub, {"phoneNumber": [phone]})
        await db.commit()
    except Exception as e:
        # KC-атрибут не записался / commit упал — откатываем поля до исходных
        await db.rollback()
        me.phone, me.phone_verified_at = prev_phone, prev_verified_at
        await db.commit()
        if not isinstance(e, HTTPException):
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, "keycloak sync failed") from e
        raise
    logger.info("phone bound: user=%s phone=%s", me.id, mask_phone(phone))
    return me


async def unbind_phone(db: AsyncSession, me: User) -> User:
    """Отвязка: очистка полей + снятие KC-атрибута (тот же порядок согласованности).

    Guard (§20.9): без пароля номер — единственный способ входа; отвязка
    оставила бы аккаунт без способов входа — 409.
    """
    from app.services import keycloak_admin as kca  # noqa: PLC0415

    if not me.phone:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "phone is not bound")
    if not me.keycloak_sub:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "account is not linked to Keycloak")
    _require_kc_admin_secret()
    if not await kca.has_password(me.keycloak_sub):
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "set a password before unbinding the phone (otherwise no login method remains)",
        )

    prev_phone, prev_verified_at = me.phone, me.phone_verified_at
    me.phone, me.phone_verified_at = None, None
    try:
        admin = kca.KeycloakAdminClient.from_settings()
        await admin.update_user_attributes(me.keycloak_sub, {"phoneNumber": None})
        await db.commit()
    except Exception as e:
        await db.rollback()
        me.phone, me.phone_verified_at = prev_phone, prev_verified_at
        await db.commit()
        if not isinstance(e, HTTPException):
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, "keycloak sync failed") from e
        raise
    logger.info("phone unbound: user=%s", me.id)
    return me
