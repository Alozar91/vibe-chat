"""Клиент Keycloak Admin API (Docs/concept.md §5 «Регистрация»).

Используется только для создания пользователей при инвайт-регистрации:
передаются только username + password — персональные данные в KC не попадают
(§5: Keycloak — только identification/authentication).

Аутентификация: service-account client `backend-admin` (confidential),
grant client_credentials, роль realm-management/manage-users.
"""

from typing import Any

import httpx
from app.core.config import get_settings
from fastapi import HTTPException, status


class KeycloakAdminClient:
    """Минимальный клиент Admin API: token + create user. Без внешних зависимостей."""

    @classmethod
    def from_settings(cls) -> "KeycloakAdminClient":
        """Клиент из настроек без проверки секрета (вызывающий код решает, что с 503)."""
        settings = get_settings()
        return cls(
            base_url=settings.keycloak_url,
            realm=settings.keycloak_realm,
            client_id=settings.keycloak_admin_client_id,
            client_secret=settings.keycloak_admin_client_secret,
        )

    def __init__(self, base_url: str, realm: str, client_id: str, client_secret: str) -> None:
        self._base_url = base_url.rstrip("/")
        self._realm = realm
        self._client_id = client_id
        self._client_secret = client_secret

    async def _token(self) -> str:
        """client_credentials grant сервис-аккаунта."""
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                f"{self._base_url}/realms/{self._realm}/protocol/openid-connect/token",
                data={
                    "grant_type": "client_credentials",
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                },
            )
        if resp.status_code != 200:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, "keycloak admin token failed")
        data: dict[str, Any] = resp.json()
        token: str = data["access_token"]
        return token

    async def create_user(
        self,
        *,
        username: str,
        password: str | None = None,
        attributes: dict[str, list[str]] | None = None,
    ) -> str:
        """Создаёт пользователя; возвращает KC user id.

        password=None — аккаунт без пароля (регистрация по номеру, §20.8:
        единственный способ входа — телефон); attributes — технические
        атрибуты realm'а (phoneNumber, §20.5).

        409 (username занят в KC) → пробрасывается как status от KC;
        вызывающий сервис маппит в ответ клиенту.
        """
        token = await self._token()
        payload: dict[str, Any] = {"username": username, "enabled": True}
        if password is not None:
            payload["credentials"] = [{"type": "password", "value": password, "temporary": False}]
        if attributes:
            payload["attributes"] = attributes
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                f"{self._base_url}/admin/realms/{self._realm}/users",
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json=payload,
            )
        if resp.status_code == 409:
            raise HTTPException(status.HTTP_409_CONFLICT, "username already taken")
        if resp.status_code != 201:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, "keycloak user creation failed")
        location = resp.headers.get("Location", "")
        kc_id = location.rstrip("/").rsplit("/", 1)[-1] if location else ""
        if not kc_id:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, "keycloak user id missing")
        return kc_id

    async def set_password(self, *, kc_user_id: str, password: str) -> None:
        """Сброс пароля существующего пользователя (seed: переиспользование/recovery)."""
        token = await self._token()
        async with httpx.AsyncClient() as client:
            resp = await client.put(
                f"{self._base_url}/admin/realms/{self._realm}/users/{kc_user_id}/reset-password",
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json={"type": "password", "value": password, "temporary": False},
            )
        if resp.status_code != 204:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, "keycloak password reset failed")

    async def delete_user(self, kc_user_id: str) -> None:
        """Компенсация при проигрыше гонки за инвайт (§5)."""
        token = await self._token()
        async with httpx.AsyncClient() as client:
            resp = await client.delete(
                f"{self._base_url}/admin/realms/{self._realm}/users/{kc_user_id}",
                headers={"Authorization": f"Bearer {token}"},
            )
        if resp.status_code not in (204, 404):
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, "keycloak rollback failed")

    async def update_user_attributes(
        self, kc_user_id: str, attributes: dict[str, list[str] | None]
    ) -> None:
        """Merge-обновление атрибутов пользователя realm'а; None — снять атрибут.

        Используется для технического ключа phoneNumber (§20.5): SPI ищет
        пользователя по атрибуту, в JWT/клеймы он не попадает. PUT user
        representation меняет только переданные поля — существующие атрибуты
        сохраняются (читаем текущие и мержим).
        """
        token = await self._token()
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        async with httpx.AsyncClient() as client:
            resp = await client.get(
                f"{self._base_url}/admin/realms/{self._realm}/users/{kc_user_id}",
                headers=headers,
            )
            if resp.status_code != 200:
                raise HTTPException(status.HTTP_502_BAD_GATEWAY, "keycloak user lookup failed")
            user = resp.json()
            # KC 26.8 при editUsernameAllowed=true валидирует PUT-представление
            # строже: без username в теле — 400 "User name is missing". Отдаём
            # текущий username как есть (частичный PUT остальное не трогает).
            attrs: dict[str, list[str]] = dict(user.get("attributes") or {})
            for key, value in attributes.items():
                if value is None:
                    attrs.pop(key, None)
                else:
                    attrs[key] = value
            body: dict[str, object] = {"attributes": attrs}
            if user.get("username") is not None:
                body["username"] = user["username"]
            resp = await client.put(
                f"{self._base_url}/admin/realms/{self._realm}/users/{kc_user_id}",
                headers=headers,
                json=body,
            )
        if resp.status_code != 204:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, "keycloak attribute update failed")

    async def has_password(self, kc_user_id: str) -> bool:
        """Задан ли пароль у пользователя (§20.9): Admin API credentials.

        KC-сбой → 502 (вызывающий код не может принять безопасное решение молча).
        """
        token = await self._token()
        async with httpx.AsyncClient() as client:
            resp = await client.get(
                f"{self._base_url}/admin/realms/{self._realm}/users/{kc_user_id}/credentials",
                headers={"Authorization": f"Bearer {token}"},
            )
        if resp.status_code != 200:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, "keycloak credentials lookup failed")
        creds: list[dict[str, Any]] = resp.json()
        return any(c.get("type") == "password" for c in creds)

    async def rename_user(self, kc_user_id: str, username: str) -> None:
        """Смена username в KC (§20.9). 409 (занят) пробрасывается вызывающему коду."""
        token = await self._token()
        async with httpx.AsyncClient() as client:
            resp = await client.put(
                f"{self._base_url}/admin/realms/{self._realm}/users/{kc_user_id}",
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json={"username": username},
            )
        if resp.status_code == 409:
            raise HTTPException(status.HTTP_409_CONFLICT, "username already taken")
        if resp.status_code != 204:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, "keycloak username update failed")


def get_kc_admin() -> KeycloakAdminClient:
    """Клиент из настроек; не настроен secret → 503 (регистрация выключена)."""
    settings = get_settings()
    secret = settings.keycloak_admin_client_secret
    if not secret:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "registration is not configured",
        )
    return KeycloakAdminClient(
        base_url=settings.keycloak_url,
        realm=settings.keycloak_realm,
        client_id=settings.keycloak_admin_client_id,
        client_secret=secret,
    )


async def has_password(kc_user_id: str) -> bool:
    """Модульная обёртка: клиент из настроек (тестируемость через monkeypatch)."""
    admin = KeycloakAdminClient.from_settings()
    return await admin.has_password(kc_user_id)


async def rename_user(kc_user_id: str, username: str) -> None:
    """Модульная обёртка rename (§20.9)."""
    admin = KeycloakAdminClient.from_settings()
    await admin.rename_user(kc_user_id, username)


async def verify_password_direct_grant(username: str, password: str) -> bool:
    """Подтверждение текущего пароля владельцем сессии (§20.9, §21).

    ROPC конфиденциальным клиентом backend-auth (§21 — публичные гранты
    уходят; подтверждение пароля — тоже серверное). 200 = пароль верный;
    брутфорс ловит штатная brute-force protection KC; 503 если не настроен
    secret брокера, 502 если KC не отвечает.
    """
    settings = get_settings()
    if not settings.keycloak_auth_client_secret:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "auth broker not configured")
    async with httpx.AsyncClient() as client:
        try:
            resp = await client.post(
                f"{settings.keycloak_url}/realms/{settings.keycloak_realm}/protocol/openid-connect/token",
                data={
                    "grant_type": "password",
                    "client_id": settings.keycloak_auth_client_id,
                    "client_secret": settings.keycloak_auth_client_secret,
                    "username": username,
                    "password": password,
                    "scope": "openid",
                },
            )
        except httpx.HTTPError as e:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, "keycloak unavailable") from e
    return resp.status_code == 200
