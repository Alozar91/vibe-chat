"""Профиль пользователя: обновление персональных данных (Docs/concept.md §5, §12).

Персональные данные (имя, фамилия, почта, display_name, аватар, часовой пояс)
живут только в системе — Keycloak отвечает только за идентификацию/аутентификацию.
"""

from zoneinfo import available_timezones

from app.models.user import User
from app.services.invites import acquire_username_lock, release_username_lock
from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


def _require_kc_sub(me: User) -> str:
    if not me.keycloak_sub:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "account is not linked to Keycloak")
    return me.keycloak_sub


async def _require_password_confirmation(me: User, current_password: str | None) -> None:
    """Подтверждение текущим паролем, если он задан (§20.9).

    Проверка ROPC (direct grant клиента frontend): 200 — верный, иначе 403.
    У аккаунта без пароля (регистрация по номеру, §20.8) подтверждение не
    требуется — пароль/логин задаются первый раз.
    """
    from app.services import keycloak_admin as kca  # noqa: PLC0415

    kc_sub = _require_kc_sub(me)
    if not await kca.has_password(kc_sub):
        return
    if not current_password:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "current password required")
    if not await kca.verify_password_direct_grant(me.username, current_password):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "invalid credentials")


async def update_profile(
    db: AsyncSession,
    *,
    user_id: str,
    updates: dict[str, object],
) -> User:
    """PATCH /users/me: частичное обновление профиля.

    Пользователь перечитывается в переданной сессии по `user_id` (ORM-инстанс
    привязан к сессии, создавшей его). `updates` — уже отфильтрованный dict
    (exclude_unset): ключ присутствует → поле меняем (None = очистить).
    timezone валидируется по IANA; невалидный — 422 (у пользователя есть явная
    настройка, в отличие от сообщений, где невалидный пояс молча становится
    NULL — §6).
    """
    user = await db.get(User, user_id)
    if user is None or not user.is_active:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "account deactivated")

    if "timezone" in updates and updates["timezone"] is not None:
        tz_name = str(updates["timezone"])
        if tz_name not in available_timezones():
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "invalid IANA timezone")

    allowed = {
        "display_name", "first_name", "last_name", "email", "avatar_file_id",
        "time_display", "timezone", "phone_visibility",  # телефон — только верификацией (§20.5)
    }
    for key, value in updates.items():
        if key in allowed:
            setattr(user, key, value)
    await db.commit()
    await db.refresh(user)
    return user


async def change_username(db: AsyncSession, me: User, username_raw: str, current_password: str | None) -> User:
    """Смена username (§20.9): подтверждение паролем → KC rename → DB commit.

    Формат `^[a-z0-9_-]{3,32}$` (lowercase); уникальность в БД + KC
    (case-insensitive). KC-сбой после валидаций → 502 без изменений;
    сбой DB commit после KC rename → компенсирующий rename назад.
    """
    from contextlib import suppress  # noqa: PLC0415

    from app.services import keycloak_admin as kca  # noqa: PLC0415
    from app.services.phone_register import validate_username  # noqa: PLC0415

    kc_sub = _require_kc_sub(me)
    username = validate_username(username_raw)

    # подтверждение ДО блокировки: при 403 lock не должен остаться висеть
    await _require_password_confirmation(me, current_password)

    if username != me.username:
        if await db.scalar(select(User.id).where(User.username == username, User.id != me.id)) is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "username already taken")
        if not await acquire_username_lock(username):
            raise HTTPException(status.HTTP_409_CONFLICT, "username already taken")

    try:
        if username != me.username:
            await kca.rename_user(kc_sub, username)
            me.username = username
            await db.commit()
        await db.refresh(me)
        return me
    except HTTPException:
        # KC переименовал, но commit не прошёл — возвращаем KC обратно
        with suppress(Exception):
            if me.keycloak_sub == kc_sub and me.username != username:
                await kca.rename_user(kc_sub, me.username)
        raise
    finally:
        await release_username_lock(username)


async def set_password(db: AsyncSession, me: User, *, current_password: str | None, new_password: str) -> None:
    """Задать/сменить пароль (§20.9): подтверждение текущим (ROPC) → KC reset-password.

    Аккаунт без пароля (§20.8) задаёт первый пароль без подтверждения.
    """
    from app.services import keycloak_admin as kca  # noqa: PLC0415

    if len(new_password) < 8:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "password too short (min 8)")
    kc_sub = _require_kc_sub(me)
    await _require_password_confirmation(me, current_password)
    admin = kca.KeycloakAdminClient.from_settings()
    await admin.set_password(kc_user_id=kc_sub, password=new_password)
