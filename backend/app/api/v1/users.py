"""Пользователи: /users/me (GET/PATCH), поиск /users?q= (§12 — для чатов/участников, люди и боты)."""

from typing import Annotated

from app.api.deps import UserDep
from app.db.session import get_db
from app.models.user import User
from app.schemas.user import (
    AuthMethodsOut,
    MeOut,
    PasswordChangeIn,
    UsernameChangeIn,
    UserOut,
    UserUpdateIn,
)
from app.services import profile as profile_service
from fastapi import APIRouter, Depends
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

router = APIRouter(tags=["users"])

DbDep = Annotated[AsyncSession, Depends(get_db)]


@router.get("/users/me", response_model=MeOut)
async def read_me(me: UserDep) -> MeOut:
    """Себя — с телефоном (MeOut, §20.5); чужой UserOut телефонных полей не содержит."""
    return MeOut.model_validate(me)


@router.patch("/users/me", response_model=MeOut)
async def update_me(body: UserUpdateIn, me: UserDep, db: DbDep) -> MeOut:
    """Персональные данные редактируются только в системе (§5): из JWT ничего не берётся.

    Частичное обновление: отсутствующее поле не меняется, явно переданный null —
    очистить. Аватар: avatar_file_id должен быть `ready`-файлом пользователя
    (image), проверяется в сервисе. Телефон через PATCH не меняется — только
    верификацией звонком (§20.2); phone_visibility — да.
    """
    updated = await profile_service.update_profile(
        db, user_id=me.id, updates=body.model_dump(exclude_unset=True)
    )
    return MeOut.model_validate(updated)


@router.get("/users", response_model=list[UserOut])
async def search_users(q: str, me: UserDep, db: DbDep) -> list[UserOut]:
    """Поиск людей и ботов по username/display_name (is_bot в ответе, §12)."""
    pattern = f"%{q}%"
    stmt = (
        select(User)
        .where(
            or_(User.username.ilike(pattern), User.display_name.ilike(pattern)),
            User.id != me.id,
        )
        .limit(20)
    )
    found = (await db.scalars(stmt)).all()
    return [UserOut.model_validate(u) for u in found]


# --- Способы входа (§20.9) ---


@router.get("/users/me/auth-methods", response_model=AuthMethodsOut)
async def auth_methods(me: UserDep) -> AuthMethodsOut:
    """Какие способы входа настроены: пароль (KC credentials); телефон — в MeOut."""
    from app.services import keycloak_admin as kca  # noqa: PLC0415

    if not me.keycloak_sub:
        return AuthMethodsOut(has_password=False)
    return AuthMethodsOut(has_password=await kca.has_password(me.keycloak_sub))


@router.put("/users/me/username", response_model=MeOut)
async def change_username(
    body: UsernameChangeIn, me: UserDep, db: DbDep
) -> MeOut:
    """Смена логина: подтверждение текущим паролем (если задан) → KC → DB (§20.9)."""
    updated = await profile_service.change_username(db, me, body.username, body.current_password)
    return MeOut.model_validate(updated)


@router.put("/users/me/password", status_code=204)
async def change_password(body: PasswordChangeIn, me: UserDep, db: DbDep) -> None:
    """Задать (аккаунт из §20.8) или сменить пароль: подтверждение текущим (ROPC), §20.9."""
    await profile_service.set_password(
        db, me, current_password=body.current_password, new_password=body.new_password
    )
