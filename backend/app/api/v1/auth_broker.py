"""Auth-брокер, роуты (§21): вход/refresh/logout — единственные публичные
точки аутентификации вместо KC-страниц и клиентского ROPC.

Rate-limit неуспешных попыток per-IP (10/мин, §19.5-паттерн) — поверх
встроенной brute-force защиты KC (не замена, а снижение шума).
"""

import threading
import time
from collections import deque
from typing import Annotated

from app.db.session import get_db
from app.schemas.user import UserOut
from app.services import keycloak_auth as kc_auth
from app.services.server_info import require_join_code
from app.services.users import upsert_user_by_sub
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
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
