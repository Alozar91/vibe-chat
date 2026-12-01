"""Регистрация по номеру телефона (Docs/concept.md §20.8).

Аккаунт создаётся без пароля: единственный способ входа — номер (обратный
flash-call). KC-username автогенерируется (`user_<hex>`, НЕ содержит номер —
username виден другим, а номер скрыт, §20.5); персональные данные — только
в PostgreSQL. Правила доступа — как у обычной регистрации (§5): join-код,
инвайт-режим/открытая регистрация; инвайт при закрытом режиме проверяется
до звонка, потребляется атомарно при создании аккаунта.

Автовход после регистрации — без второго звонка: /api/verify/start возвращает
недавнюю verified-верификацию номера (§20.8 reuse).
"""

import re
import secrets
import uuid
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Any

from app.models.invite import Invite
from app.models.phone_verification import PhoneVerification
from app.models.user import User
from app.services.invites import (
    _check_invite_usable,
    acquire_username_lock,
    hash_invite_code,
    release_username_lock,
)
from app.services.phone_verify import STATUS_VERIFIED, status_of
from fastapi import HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

USERNAME_PREFIX = "user_"
USERNAME_RE = re.compile(r"^[a-z0-9_-]{3,32}$")


def generate_username() -> str:
    """user_ + 12 hex-символов; не содержит номер (приватность, §20.8)."""
    return f"{USERNAME_PREFIX}{secrets.token_hex(6)}"


def validate_username(username: str) -> str:
    """Нормализация (lowercase) + формат; 422 при нарушении (§20.9)."""
    username = (username or "").strip().lower()
    if not USERNAME_RE.match(username):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "invalid username: 3-32 chars, a-z 0-9 _ -",
        )
    return username


async def check_invite_pre_start(
    db: AsyncSession, *, invite_code: str | None, open_registration: bool
) -> None:
    """Закрытый режим без кода/с невалидным кодом → отказ ДО звонка (§20.8).

    Код не потребляется здесь — только проверка живости (потребление атомарное
    в complete; между start и complete код может быть израсходован другой
    регистрацией — тогда complete честно вернёт 410).
    """
    if invite_code:
        invite = await db.scalar(select(Invite).where(Invite.code_hash == hash_invite_code(invite_code)))
        if invite is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "invite not found")
        _check_invite_usable(invite)
    elif not open_registration:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "invite code required")


async def register_by_phone(
    db: AsyncSession,
    *,
    verification_id: str,
    display_name: str | None,
    invite_code: str | None,
    open_registration: bool,
    kc_admin: Any = None,
) -> User:
    """Создание аккаунта по verified-верификации номера (§20.8).

    Порядок: верификация (user_id NULL, verified, номер свободен) → username
    сгенерирован и свободен → KC-аккаунт без пароля (+атрибут phoneNumber) →
    атомарное потребление инвайта → локальный пользователь (keycloak_sub
    известен сразу). Ошибки после создания KC-аккаунта → компенсирующее
    удаление (как в обычной регистрации, §5).
    """
    from app.services import keycloak_admin as kca  # noqa: PLC0415

    v = await db.get(PhoneVerification, verification_id)
    if v is None or v.user_id is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "verification not found")
    if status_of(v) != STATUS_VERIFIED:
        raise HTTPException(status.HTTP_409_CONFLICT, f"verification is {status_of(v)}")

    taken = (await db.scalars(select(User.id).where(User.phone == v.phone))).first()
    if taken is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "phone already registered")

    # Инвайт: при закрытом режиме обязателен (проверка живости); потребление ниже
    invite = None
    if invite_code:
        invite = await db.scalar(select(Invite).where(Invite.code_hash == hash_invite_code(invite_code)))
        if invite is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "invite not found")
        _check_invite_usable(invite)
    elif not open_registration:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "invite code required")

    username = await _generate_free_username(db)
    if not await acquire_username_lock(username):
        raise HTTPException(status.HTTP_409_CONFLICT, "username already taken")

    kc_user_id: str | None = None
    try:
        admin = kc_admin if kc_admin is not None else kca.KeycloakAdminClient.from_settings()
        kc_user_id = await admin.create_user(
            username=username, password=None, attributes={"phoneNumber": [v.phone]}
        )

        if invite is not None:
            stmt = (
                update(Invite)
                .where(
                    Invite.id == invite.id,
                    Invite.deactivated_at.is_(None),
                    (Invite.max_uses.is_(None)) | (Invite.uses_count < Invite.max_uses),
                )
                .values(uses_count=Invite.uses_count + 1)
            )
            result = await db.execute(stmt)
            if not getattr(result, "rowcount", 0):
                raise HTTPException(status.HTTP_410_GONE, "invite exhausted")

        user = User(
            id=str(uuid.uuid4()),
            keycloak_sub=kc_user_id,  # известен сразу — JIT-поиск не нужен (§20.8)
            username=username,
            display_name=(display_name or username)[:255],
            is_bot=False,
            is_active=True,
            phone=v.phone,
            phone_verified_at=v.verified_at,
            phone_visibility="hidden",
        )
        db.add(user)
        await db.commit()
        await db.refresh(user)
        return user
    except HTTPException:
        if kc_user_id is not None:
            with suppress(Exception):
                admin = kca.KeycloakAdminClient.from_settings()
                await admin.delete_user(kc_user_id)
        raise
    finally:
        await release_username_lock(username)


async def _generate_free_username(db: AsyncSession) -> str:
    """Свободный автогенерированный username (до 5 попыток, §20.8)."""
    for _ in range(5):
        candidate = generate_username()
        if await db.scalar(select(User.id).where(User.username == candidate)) is None:
            return candidate
    raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "could not generate username, try again")


def verified_recently_cutoff(seconds: int) -> datetime:
    """Граница окна reuse verified-верификаций (§20.8)."""
    return datetime.now(UTC) - timedelta(seconds=seconds)
