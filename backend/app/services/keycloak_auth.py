"""Auth-брокер (§21): ROPC от имени бэкенда. Клиенты не ходят в Keycloak.

Бэкенд — единственная публичная точка входа аутентификации: `/auth/login`
(R OPC grant_type=password конфиденциальным клиентом `backend-auth`),
`/auth/refresh`, `/auth/logout`. Токены — те же KC JWT (aud `backend-api` через
default client scope) — весь остальной пайплайн (§5.4, WS-тикеты, LiveKit) не
меняется. Ошибки KC маппятся на API-коды:

- «Invalid user credentials» → 401 invalid_credentials
- «Account is not fully set up» → 403 account_not_set_up (required actions)
- «Account is disabled» → 403 account_disabled
- Keycloak недоступен/5xx → 502; secret не настроен → 503
"""

import logging
from typing import Any

import httpx
import jwt
from app.core.config import get_settings
from fastapi import HTTPException, status

logger = logging.getLogger(__name__)

_TIMEOUT = httpx.Timeout(15.0)


def _token_url() -> str:
    s = get_settings()
    return f"{s.keycloak_url}/realms/{s.keycloak_realm}/protocol/openid-connect/token"


def _logout_url() -> str:
    s = get_settings()
    return f"{s.keycloak_url}/realms/{s.keycloak_realm}/protocol/openid-connect/logout"


def _client_auth() -> dict[str, str]:
    """client_id/secret брокера; не настроен secret → 503 (как §5 для admin)."""
    s = get_settings()
    if not s.keycloak_auth_client_secret:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "auth broker not configured")
    return {
        "client_id": s.keycloak_auth_client_id,
        "client_secret": s.keycloak_auth_client_secret,
    }


def _map_token_error(status_code: int, body: dict[str, Any]) -> HTTPException:
    """KC-ошибка token endpoint → API-ошибка (§21.2)."""
    desc = str(body.get("error_description", ""))
    error = str(body.get("error", ""))
    if status_code == 400 and error == "invalid_grant":
        if "not fully set up" in desc:
            return HTTPException(status.HTTP_403_FORBIDDEN, "account_not_set_up")
        if "disabled" in desc.lower():
            return HTTPException(status.HTTP_403_FORBIDDEN, "account_disabled")
        return HTTPException(status.HTTP_401_UNAUTHORIZED, "invalid_credentials")
    if status_code == 400 and error in ("invalid_request", "unauthorized_client", "invalid_client"):
        # misconfig брокера (direct grants off, клиент disabled) — не вина юзера
        logger.error("keycloak token endpoint rejected client: %s %s", error, desc)
        return HTTPException(status.HTTP_502_BAD_GATEWAY, "keycloak rejected auth client")
    logger.warning("keycloak token endpoint error %s: %s %s", status_code, error, desc)
    return HTTPException(status.HTTP_502_BAD_GATEWAY, "keycloak unavailable")


async def login_with_password(username: str, password: str) -> dict[str, Any]:
    """ROPC (§21.2) → ответ token endpoint (access/refresh/expires_in)."""
    data = _client_auth() | {
        "grant_type": "password",
        "username": username,
        "password": password,
        "scope": "openid",
    }
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            r = await client.post(_token_url(), data=data)
    except httpx.HTTPError:
        logger.exception("keycloak token endpoint unreachable")
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "keycloak unavailable") from None
    if r.status_code != 200:
        try:
            body: dict[str, Any] = r.json()
        except ValueError:
            body = {}
        raise _map_token_error(r.status_code, body)
    result: dict[str, Any] = r.json()
    return result


async def refresh_token(refresh_token: str) -> dict[str, Any]:
    """Refresh grant (§21.2): прокси к KC; просроченный/отозванный → 401."""
    data = _client_auth() | {"grant_type": "refresh_token", "refresh_token": refresh_token}
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            r = await client.post(_token_url(), data=data)
    except httpx.HTTPError:
        logger.exception("keycloak token endpoint unreachable")
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "keycloak unavailable") from None
    if r.status_code != 200:
        try:
            body: dict[str, Any] = r.json()
        except ValueError:
            body = {}
        raise _map_token_error(r.status_code, body)
    result: dict[str, Any] = r.json()
    return result


def decode_unverified(access_token: str) -> dict[str, Any]:
    """Клеймы access-токена БЕЗ проверки подписи (§21.2).

    Токен получен бэкендом от KC напрямую по доверенной сети — подпись уже
    гарантирована источником; чтение клеймов только для идентификации
    (sub/preferred_username — §5, персональные данные из JWT не читаются).
    """
    return jwt.decode(
        access_token,
        options={
            "verify_signature": False,
            "verify_exp": False,
            "verify_aud": False,
            "verify_iss": False,
        },
    )


async def login_phone_direct(username: str, otp_code: str) -> dict[str, Any]:
    """Телефонный вход (§21.3): direct grant клиентом `backend-phone`.

    password = одноразовый код из Valkey: SPI-аутентификатор phone-direct-auth
    потребляет его через /api/otp/consume и находит пользователя по KC-атрибуту
    phoneNumber. Ошибки маппятся как у парольного входа; invalid_grant здесь —
    сбой SPI/кода, а не неверный пароль пользователя.
    """
    settings = get_settings()
    if not settings.keycloak_auth_client_secret:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "auth broker not configured")
    data = {
        "grant_type": "password",
        "client_id": settings.keycloak_phone_client_id,
        "client_secret": settings.keycloak_auth_client_secret,
        "username": username,
        "password": otp_code,
        "scope": "openid",
    }
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            r = await client.post(_token_url(), data=data)
    except httpx.HTTPError:
        logger.exception("keycloak token endpoint unreachable")
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "keycloak unavailable") from None
    if r.status_code != 200:
        try:
            body: dict[str, Any] = r.json()
        except ValueError:
            body = {}
        raise _map_token_error(r.status_code, body)
    result: dict[str, Any] = r.json()
    return result


async def revoke_refresh(refresh_token: str) -> None:
    """Revoke refresh-токена (OIDC logout endpoint). Best-effort: сбой логируется,
    204 клиенту не мешает (сессия на клиенте всё равно чистится)."""
    data = _client_auth() | {"refresh_token": refresh_token}
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            r = await client.post(_logout_url(), data=data)
    except httpx.HTTPError:
        logger.exception("keycloak logout endpoint unreachable")
        return
    if r.status_code >= 300:
        logger.warning("keycloak revoke failed: %s %s", r.status_code, r.text[:200])
