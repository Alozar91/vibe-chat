"""Регистрация по номеру (§20.8) и способы входа (§20.9)."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

import pytest
from app.api.deps import current_user
from app.core import valkey as valkey_core
from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.invite import Invite
from app.models.phone_verification import PhoneVerification
from app.models.user import User
from app.services import keycloak_admin as kc_admin_mod
from app.services import phone_verify
from app.services.invites import hash_invite_code
from app.services.users import upsert_user_by_sub
from fastapi import Depends, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from tests.test_phone_auth import FakeValkey, fake_kc_holder


class FakeKCAdminFull:
    """KC Admin: создание/переименование/пароли/атрибуты в памяти (§20.8-20.9)."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        self.users: dict[str, dict[str, Any]] = {}  # kc_id → {username, password, attributes}
        self.fail = False

    @classmethod
    def from_settings(cls) -> "FakeKCAdminFull":
        assert fake_kc_holder.kc is not None
        return fake_kc_holder.kc  # type: ignore[return-value]

    async def _token(self) -> str:
        return "fake-token"

    def _check(self) -> None:
        if self.fail:
            raise HTTPException(502, "keycloak unavailable")

    async def create_user(
        self, *, username: str, password: str | None = None, attributes: dict[str, list[str]] | None = None
    ) -> str:
        self._check()
        if any(u["username"] == username for u in self.users.values()):
            raise HTTPException(409, "username already taken")
        kc_id = f"kc-{uuid.uuid4().hex[:8]}"
        self.users[kc_id] = {"username": username, "password": password, "attributes": attributes or {}}
        return kc_id

    async def delete_user(self, kc_user_id: str) -> None:
        self._check()
        self.users.pop(kc_user_id, None)

    async def rename_user(self, kc_user_id: str, username: str) -> None:
        self._check()
        if any(u["username"] == username for k, u in self.users.items() if k != kc_user_id):
            raise HTTPException(409, "username already taken")
        self.users[kc_user_id]["username"] = username

    async def has_password(self, kc_user_id: str) -> bool:
        return self.users.get(kc_user_id, {}).get("password") is not None

    async def set_password(self, *, kc_user_id: str, password: str) -> None:
        self._check()
        self.users[kc_user_id]["password"] = password

    async def update_user_attributes(
        self, kc_user_id: str, attributes: dict[str, list[str] | None]
    ) -> None:
        self._check()
        attrs = self.users[kc_user_id]["attributes"]
        for k, v in attributes.items():
            if v is None:
                attrs.pop(k, None)
            else:
                attrs[k] = v


@pytest.fixture
def vk(monkeypatch: pytest.MonkeyPatch) -> FakeValkey:
    fake = FakeValkey()
    monkeypatch.setattr(valkey_core, "get_valkey", lambda: fake)
    monkeypatch.setattr(valkey_core, "_client", None)
    return fake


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


@pytest.fixture
def env(db: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> FakeKCAdminFull:
    """MOCK-телефон + Admin-секрет + открытая регистрация + fake KC."""
    s = get_settings()
    monkeypatch.setattr(s, "phone_mock", True)
    monkeypatch.setattr(s, "phone_verify_api_key", "test-key")
    monkeypatch.setattr(s, "keycloak_admin_client_secret", "kc-secret")
    monkeypatch.setattr(s, "open_registration", True)
    monkeypatch.setattr(phone_verify, "_rate_limiter", phone_verify.RateLimiter(5, 600))
    fake = FakeKCAdminFull()
    fake_kc_holder.kc = fake  # type: ignore[assignment]
    monkeypatch.setattr(kc_admin_mod, "KeycloakAdminClient", FakeKCAdminFull)
    return fake


async def me_as(db: AsyncSession, user_id: str) -> None:
    async def _override(_db: Annotated[AsyncSession, Depends(get_db)]) -> User:
        user = await _db.get(User, user_id)
        assert user is not None
        return user

    app.dependency_overrides[current_user] = _override


async def ac() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def start_register(c: AsyncClient, phone: str, **kw: str) -> Any:
    return await c.post("/api/v1/auth/register/phone/start", json={"phone": phone, **kw})


async def simulate(c: AsyncClient, vid: str) -> Any:
    return await c.post(
        "/api/v1/phone/dev/simulate", json={"verification_id": vid}, headers={"X-Api-Key": "test-key"}
    )


# --- регистрация по номеру ---


@pytest.mark.asyncio
async def test_register_by_phone_full(db: AsyncSession, env: FakeKCAdminFull) -> None:
    async with await ac() as c:
        r = await start_register(c, "89991234567")
        assert r.status_code == 201, r.text
        vid = r.json()["verification_id"]
        r = await simulate(c, vid)
        assert r.status_code == 200
        r = await c.post(
            "/api/v1/auth/register/phone/complete",
            json={"verification_id": vid, "display_name": "НомерНик"},
        )
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["phone"] == "79991234567"
        assert body["username"].startswith("user_")
        assert body["display_name"] == "НомерНик"
        # KC-аккаунт: без пароля, с атрибутом phoneNumber
        kid = body["id"]  # локальный id == keycloak_sub? нет — проверим через БД
        user = (await db.scalars(select(User).where(User.username == body["username"]))).one()
        assert user.keycloak_sub in env.users
        kc_user = env.users[user.keycloak_sub]
        assert kc_user["password"] is None
        assert kc_user["attributes"]["phoneNumber"] == ["79991234567"]
        assert user.phone_verified_at is not None
        assert user.phone_visibility == "hidden"
        assert user.username == kc_user["username"]
        _ = kid


@pytest.mark.asyncio
async def test_register_phone_requires_verified(db: AsyncSession, env: FakeKCAdminFull) -> None:
    async with await ac() as c:
        r = await start_register(c, "89991234567")
        vid = r.json()["verification_id"]
        r = await c.post("/api/v1/auth/register/phone/complete", json={"verification_id": vid})
        assert r.status_code == 409  # ещё pending
        assert r.json()["detail"] == "verification is pending"


@pytest.mark.asyncio
async def test_register_phone_closed_mode_invite(db: AsyncSession, env: FakeKCAdminFull, monkeypatch: pytest.MonkeyPatch) -> None:
    s = get_settings()
    monkeypatch.setattr(s, "open_registration", False)
    admin_user = await upsert_user_by_sub(db, sub="sub-admin", preferred_username="admin")
    async with await ac() as c:
        r = await start_register(c, "89991234567")
        assert r.status_code == 422  # без кода звонок не начинается
        invite = Invite(
            id=str(uuid.uuid4()), code_hash=hash_invite_code("vh_secret"),
            created_by=admin_user.id, max_uses=1,
        )
        db.add(invite)
        await db.commit()
        r = await start_register(c, "89991234567", invite_code="vh_wrong")
        assert r.status_code == 404
        r = await start_register(c, "89991234567", invite_code="vh_secret")
        assert r.status_code == 201
        vid = r.json()["verification_id"]
        await simulate(c, vid)
        r = await c.post(
            "/api/v1/auth/register/phone/complete",
            json={"verification_id": vid, "invite_code": "vh_secret"},
        )
        assert r.status_code == 201
        await db.refresh(invite)
        assert invite.uses_count == 1
        # вторая регистрация по тому же коду — исчерпан
        r = await start_register(c, "89990001122", invite_code="vh_secret")
        assert r.status_code == 410


@pytest.mark.asyncio
async def test_register_phone_taken_phone(db: AsyncSession, env: FakeKCAdminFull) -> None:
    async with await ac() as c:
        r = await start_register(c, "89991234567")
        vid = r.json()["verification_id"]
        await simulate(c, vid)
        r = await c.post("/api/v1/auth/register/phone/complete", json={"verification_id": vid})
        assert r.status_code == 201
        # повторная регистрация того же номера — 409 на старте
        r = await start_register(c, "89991234567")
        assert r.status_code == 409


@pytest.mark.asyncio
async def test_register_phone_kc_down_no_user(db: AsyncSession, env: FakeKCAdminFull) -> None:
    async with await ac() as c:
        r = await start_register(c, "89991234567")
        vid = r.json()["verification_id"]
        await simulate(c, vid)
        env.fail = True
        r = await c.post("/api/v1/auth/register/phone/complete", json={"verification_id": vid})
        assert r.status_code == 502
        env.fail = False
        assert (await db.scalars(select(User))).first() is None
        assert env.users == {}  # компенсирующее удаление


@pytest.mark.asyncio
async def test_spi_start_reuses_recent_verified(db: AsyncSession, env: FakeKCAdminFull) -> None:
    """Вход по телефону сразу после регистрации — без второго звонка (§20.8)."""
    async with await ac() as c:
        r = await start_register(c, "89991234567")
        vid = r.json()["verification_id"]
        await simulate(c, vid)
        r = await c.post(
            "/api/v1/auth/register/phone/complete", json={"verification_id": vid}
        )
        assert r.status_code == 201
        # SPI-старт входа с тем же номером → та же верификация (verified)
        r = await c.post(
            "/api/verify/start",
            json={"phone": "79991234567", "session_ref": "kc-s1"},
            headers={"X-Api-Key": "test-key"},
        )
        assert r.status_code == 200, r.text
        assert r.json()["verification_id"] == vid
        r = await c.get(f"/api/verify/{vid}/status", headers={"X-Api-Key": "test-key"})
        assert r.json()["status"] == "verified"


@pytest.mark.asyncio
async def test_spi_reuse_window_expires(db: AsyncSession, env: FakeKCAdminFull) -> None:
    async with await ac() as c:
        r = await start_register(c, "89991234567")
        vid = r.json()["verification_id"]
        await simulate(c, vid)
        # вне окна reuse (по умолчанию 180 с)
        v = await db.get(PhoneVerification, vid)
        v.verified_at = datetime.now(UTC) - timedelta(seconds=181)
        await db.commit()
        r = await c.post(
            "/api/verify/start", json={"phone": "79991234567"}, headers={"X-Api-Key": "test-key"}
        )
        assert r.status_code == 200
        assert r.json()["verification_id"] != vid  # новый звонок


# --- способы входа (§20.9) ---


@pytest.mark.asyncio
async def test_auth_methods_and_first_password(db: AsyncSession, env: FakeKCAdminFull) -> None:
    alice = await upsert_user_by_sub(db, sub="kc-a1", preferred_username="alice")
    env.users["kc-a1"] = {"username": "alice", "password": None, "attributes": {}}
    await me_as(db, alice.id)
    async with await ac() as c:
        r = await c.get("/api/v1/users/me/auth-methods")
        assert r.json() == {"has_password": False}
        # без пароля — задаётся без подтверждения
        r = await c.put("/api/v1/users/me/password", json={"new_password": "NewPass-123"})
        assert r.status_code == 204, r.text
        assert (await c.get("/api/v1/users/me/auth-methods")).json() == {"has_password": True}


@pytest.mark.asyncio
async def test_password_change_requires_current(db: AsyncSession, env: FakeKCAdminFull, monkeypatch: pytest.MonkeyPatch) -> None:
    alice = await upsert_user_by_sub(db, sub="kc-a1", preferred_username="alice")
    env.users["kc-a1"] = {"username": "alice", "password": "OldPass-123", "attributes": {}}
    await me_as(db, alice.id)

    async def fake_verify(username: str, password: str) -> bool:
        return username == "alice" and password == "OldPass-123"

    monkeypatch.setattr(kc_admin_mod, "verify_password_direct_grant", fake_verify)
    async with await ac() as c:
        r = await c.put("/api/v1/users/me/password", json={"new_password": "NewPass-123"})
        assert r.status_code == 403  # текущий обязателен
        r = await c.put(
            "/api/v1/users/me/password",
            json={"current_password": "wrong", "new_password": "NewPass-123"},
        )
        assert r.status_code == 403
        r = await c.put(
            "/api/v1/users/me/password",
            json={"current_password": "OldPass-123", "new_password": "NewPass-123"},
        )
        assert r.status_code == 204
        assert env.users["kc-a1"]["password"] == "NewPass-123"
        # короткий пароль — 422
        r = await c.put(
            "/api/v1/users/me/password",
            json={"current_password": "NewPass-123", "new_password": "short"},
        )
        assert r.status_code == 422


@pytest.mark.asyncio
async def test_username_change(db: AsyncSession, env: FakeKCAdminFull, monkeypatch: pytest.MonkeyPatch) -> None:
    alice = await upsert_user_by_sub(db, sub="kc-a1", preferred_username="alice")
    await upsert_user_by_sub(db, sub="kc-b1", preferred_username="bob")
    env.users["kc-a1"] = {"username": "alice", "password": "Pass-12345", "attributes": {}}
    env.users["kc-b1"] = {"username": "bob", "password": None, "attributes": {}}
    await me_as(db, alice.id)

    async def fake_verify(username: str, password: str) -> bool:
        # после rename проверка идёт по НОВОМУ username (как в реальном KC)
        return username in ("alice", "alice2") and password == "Pass-12345"

    monkeypatch.setattr(kc_admin_mod, "verify_password_direct_grant", fake_verify)
    async with await ac() as c:
        r = await c.put("/api/v1/users/me/username", json={"username": "Alice2"})
        assert r.status_code == 403  # пароль задан, подтверждение не передано
        r = await c.put("/api/v1/users/me/username", json={"username": "bob"})
        # подтверждение идёт ДО проверки занятости: неверный пароль важнее
        assert r.status_code == 403
        r = await c.put(
            "/api/v1/users/me/username",
            json={"username": "bob", "current_password": "Pass-12345"},
        )
        assert r.status_code == 409  # пароль верный, но логин занят
        r = await c.put("/api/v1/users/me/username", json={"username": "bad name!"})
        assert r.status_code == 422
        r = await c.put(
            "/api/v1/users/me/username",
            json={"username": "alice2", "current_password": "Pass-12345"},
        )
        assert r.status_code == 200
        assert r.json()["username"] == "alice2"
        assert env.users["kc-a1"]["username"] == "alice2"
        # KC-сбой — БД не меняется
        env.fail = True
        r = await c.put(
            "/api/v1/users/me/username",
            json={"username": "alice3", "current_password": "Pass-12345"},
        )
        assert r.status_code == 502
        env.fail = False
        assert (await c.get("/api/v1/users/me")).json()["username"] == "alice2"


@pytest.mark.asyncio
async def test_username_change_phone_only_no_password(db: AsyncSession, env: FakeKCAdminFull) -> None:
    """Аккаунт из §20.8 меняет логин без подтверждения (пароля нет)."""
    alice = await upsert_user_by_sub(db, sub="kc-a1", preferred_username="user_abc123def456")
    env.users["kc-a1"] = {"username": "user_abc123def456", "password": None, "attributes": {}}
    await me_as(db, alice.id)
    async with await ac() as c:
        r = await c.put("/api/v1/users/me/username", json={"username": "nice_name"})
        assert r.status_code == 200
        assert r.json()["username"] == "nice_name"
        assert env.users["kc-a1"]["username"] == "nice_name"
