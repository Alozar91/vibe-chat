"""Тесты auth-брокера (§21): /auth/login, /auth/refresh, /auth/logout.

KC подменяется на уровне `keycloak_auth.token_request`/`revoke_refresh` —
сервис тонкий, httpx наружу не идёт. Rate-limit и фейс-контроль — как в §19.5.
"""

from collections.abc import AsyncIterator
from typing import Any

import pytest
from app.core import valkey as valkey_core
from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.services import keycloak_auth as kc_auth
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


class FakeValkey:
    async def get(self, key: str) -> str | None:
        return None

    async def aclose(self) -> None:
        pass


class FakeKC:
    """Мок token endpoint: маршрутизация по grant/username, управляемые ошибки."""

    def __init__(self) -> None:
        self.passwords: dict[str, str] = {"alice": "wonderland"}
        self.error: tuple[int, dict[str, str]] | None = None  # (status, body) вместо успеха
        self.revoked: list[str] = []
        self.calls: list[dict[str, str]] = []

    def _ok(self, username: str) -> dict[str, Any]:
        # sub детерминирован по username — тесты проверяют upsert по нему
        return {
            "access_token": _mk_token(sub=f"sub-{username}", username=username),
            "refresh_token": f"rt-{username}",
            "expires_in": 300,
            "token_type": "Bearer",
        }

    async def token_request(self, data: dict[str, str]) -> dict[str, Any]:
        self.calls.append(data)
        if self.error is not None:
            status_code, body = self.error
            if status_code == 200:  # «ошибка» 200 — не бывает; для 5xx-маппинга
                return self._ok(data.get("username", "alice"))

            raise kc_auth._map_token_error(status_code, body)
        grant = data.get("grant_type")
        if grant == "password":
            username = data.get("username", "")
            if self.passwords.get(username) == data.get("password"):
                return self._ok(username)

            raise kc_auth._map_token_error(
                400,
                {
                    "error": "invalid_grant",
                    "error_description": "Invalid user credentials",
                },
            )
        if grant == "refresh_token":
            rt = data.get("refresh_token", "")
            if rt.startswith("rt-"):
                return self._ok(rt[3:])

            raise kc_auth._map_token_error(
                400,
                {
                    "error": "invalid_grant",
                    "error_description": "Session not active",
                },
            )
        raise AssertionError(f"unexpected grant {grant}")

    async def revoke_refresh(self, refresh_token: str) -> None:
        self.revoked.append(refresh_token)


def _mk_token(sub: str, username: str) -> str:
    """Мини-JWT без подписи (декодируется decode_unverified)."""
    import base64
    import json

    header = base64.urlsafe_b64encode(json.dumps({"alg": "none", "typ": "JWT"}).encode())
    payload = base64.urlsafe_b64encode(
        json.dumps({"sub": sub, "preferred_username": username, "exp": 9999999999}).encode()
    )
    return f"{header.decode().rstrip('=')}.{payload.decode().rstrip('=')}."


@pytest.fixture
async def fake_kc(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[FakeKC]:
    fake = FakeKC()

    async def fake_login(username: str, password: str) -> dict[str, Any]:
        kc_auth._client_auth()  # как в реальном сервисе: secret-гейт до httpx
        return await fake.token_request(
            {
                "grant_type": "password",
                "username": username,
                "password": password,
            }
        )

    async def fake_refresh(refresh_token: str) -> dict[str, Any]:
        kc_auth._client_auth()
        return await fake.token_request(
            {"grant_type": "refresh_token", "refresh_token": refresh_token}
        )

    monkeypatch.setattr(kc_auth, "login_with_password", fake_login)
    monkeypatch.setattr(kc_auth, "refresh_token", fake_refresh)
    monkeypatch.setattr(kc_auth, "revoke_refresh", fake.revoke_refresh)
    yield fake


@pytest.fixture(autouse=True)
def broker_env(monkeypatch: pytest.MonkeyPatch) -> None:
    # get_settings кэшируется — мутируем живой объект
    get_settings().keycloak_auth_client_secret = "test-secret"
    from app.api.v1 import auth_broker

    auth_broker.reset_login_rate_limit()
    yield
    auth_broker.reset_login_rate_limit()


@pytest.fixture
def vk(monkeypatch: pytest.MonkeyPatch) -> FakeValkey:
    monkeypatch.setattr(valkey_core, "get_valkey", lambda: FakeValkey())
    monkeypatch.setattr(valkey_core, "_client", None)
    return FakeValkey()


@pytest.fixture
async def db(vk: FakeValkey) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)

    async def override_get_db() -> AsyncIterator[AsyncSession]:
        async with maker() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    async with maker() as session:
        yield session
    app.dependency_overrides.clear()
    await engine.dispose()


async def ac() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


# --- /auth/login ---


@pytest.mark.asyncio
async def test_login_ok_creates_user(db: AsyncSession, fake_kc: FakeKC) -> None:
    async with await ac() as c:
        r = await c.post("/api/v1/auth/login", json={"username": "alice", "password": "wonderland"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["access_token"].startswith("eyJ")
        assert body["refresh_token"] == "rt-alice"
        assert body["token_type"] == "Bearer"
        assert body["expires_in"] == 300
        # upsert по sub из токена
        assert body["user"]["username"] == "alice"
        from app.services.users import upsert_user_by_sub

        user = await upsert_user_by_sub(db, sub="sub-alice", preferred_username="alice")
        assert user.id == body["user"]["id"]


@pytest.mark.asyncio
async def test_login_invalid_credentials(db: AsyncSession, fake_kc: FakeKC) -> None:
    async with await ac() as c:
        r = await c.post("/api/v1/auth/login", json={"username": "alice", "password": "wrong"})
        assert r.status_code == 401
        assert r.json()["detail"] == "invalid_credentials"


@pytest.mark.asyncio
async def test_login_not_fully_set_up(db: AsyncSession, fake_kc: FakeKC) -> None:
    fake_kc.error = (
        400,
        {"error": "invalid_grant", "error_description": "Account is not fully set up"},
    )
    async with await ac() as c:
        r = await c.post("/api/v1/auth/login", json={"username": "alice", "password": "wonderland"})
        assert r.status_code == 403
        assert r.json()["detail"] == "account_not_set_up"


@pytest.mark.asyncio
async def test_login_account_disabled(db: AsyncSession, fake_kc: FakeKC) -> None:
    fake_kc.error = (400, {"error": "invalid_grant", "error_description": "Account is disabled"})
    async with await ac() as c:
        r = await c.post("/api/v1/auth/login", json={"username": "alice", "password": "wonderland"})
        assert r.status_code == 403
        assert r.json()["detail"] == "account_disabled"


@pytest.mark.asyncio
async def test_login_kc_misconfig_maps_502(db: AsyncSession, fake_kc: FakeKC) -> None:
    fake_kc.error = (
        400,
        {"error": "unauthorized_client", "error_description": "direct grants off"},
    )
    async with await ac() as c:
        r = await c.post("/api/v1/auth/login", json={"username": "alice", "password": "wonderland"})
        assert r.status_code == 502


@pytest.mark.asyncio
async def test_login_secret_not_configured(db: AsyncSession, fake_kc: FakeKC) -> None:
    get_settings().keycloak_auth_client_secret = ""
    async with await ac() as c:
        r = await c.post("/api/v1/auth/login", json={"username": "alice", "password": "wonderland"})
        assert r.status_code == 503


@pytest.mark.asyncio
async def test_login_rate_limited_after_failures(db: AsyncSession, fake_kc: FakeKC) -> None:
    async with await ac() as c:
        for _ in range(10):
            r = await c.post("/api/v1/auth/login", json={"username": "alice", "password": "wrong"})
            assert r.status_code == 401
        r = await c.post("/api/v1/auth/login", json={"username": "alice", "password": "wrong"})
        assert r.status_code == 429
        # успех после чужого IP сбрасывать не должен — лимит per-IP, тест с того же IP
        r = await c.post(
            "/api/v1/auth/login",
            json={"username": "alice", "password": "wonderland"},
            headers={"x-forwarded-for": "9.9.9.9"},
        )
        assert r.status_code == 200  # другой IP — не лимитирован


@pytest.mark.asyncio
async def test_login_join_code_required(db: AsyncSession, fake_kc: FakeKC) -> None:
    get_settings().join_code = "secret-word"
    try:
        async with await ac() as c:
            r = await c.post(
                "/api/v1/auth/login", json={"username": "alice", "password": "wonderland"}
            )
            assert r.status_code == 403
            assert r.json()["detail"] == "join_code_required"
            r = await c.post(
                "/api/v1/auth/login",
                json={"username": "alice", "password": "wonderland"},
                headers={"X-Vibe-Join": "secret-word"},
            )
            assert r.status_code == 200
    finally:
        get_settings().join_code = ""


# --- /auth/refresh ---


@pytest.mark.asyncio
async def test_refresh_ok(db: AsyncSession, fake_kc: FakeKC) -> None:
    async with await ac() as c:
        r = await c.post("/api/v1/auth/refresh", json={"refresh_token": "rt-alice"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["access_token"].startswith("eyJ")
        assert body["refresh_token"] == "rt-alice"
        assert body["user"] is None  # user только у /auth/login


@pytest.mark.asyncio
async def test_refresh_invalid(db: AsyncSession, fake_kc: FakeKC) -> None:
    async with await ac() as c:
        r = await c.post("/api/v1/auth/refresh", json={"refresh_token": "garbage"})
        assert r.status_code == 401


# --- /auth/logout ---


@pytest.mark.asyncio
async def test_logout_revokes(db: AsyncSession, fake_kc: FakeKC) -> None:
    async with await ac() as c:
        r = await c.post("/api/v1/auth/logout", json={"refresh_token": "rt-alice"})
        assert r.status_code == 204
        assert fake_kc.revoked == ["rt-alice"]
