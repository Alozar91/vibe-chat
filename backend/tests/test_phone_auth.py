"""Тесты телефона (обратный Flash Call, §20): SPI-интерфейс, вебхук, bind/unbind, приватность."""

from collections.abc import AsyncIterator
from typing import Annotated

import pytest
from app.api.deps import current_user
from app.core import valkey as valkey_core
from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.user import User
from app.services import keycloak_admin as kc_admin_mod
from app.services import phone_verify
from app.services.phone_verify import normalize_phone
from app.services.users import upsert_user_by_sub
from fastapi import Depends
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine


class FakeValkey:
    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.published: list[tuple[str, str]] = []

    async def set(self, key: str, value: str, ex: int | None = None) -> None:
        self.store[key] = value

    async def get(self, key: str) -> str | None:
        return self.store.get(key)

    async def getdel(self, key: str) -> str | None:
        return self.store.pop(key, None)

    async def incr(self, key: str) -> int:
        self.store[key] = str(int(self.store.get(key, "0")) + 1)
        return int(self.store[key])

    async def decr(self, key: str) -> int:
        self.store[key] = str(int(self.store.get(key, "0")) - 1)
        return int(self.store[key])

    async def expire(self, key: str, ttl: int) -> None:
        pass

    async def delete(self, *keys: str) -> None:
        for k in keys:
            self.store.pop(k, None)

    async def publish(self, channel: str, payload: str) -> int:
        self.published.append((channel, payload))
        return 1

    async def aclose(self) -> None:
        pass


class FakeKCAdmin:
    """KC Admin API: атрибуты пишутся в память (bind/unbind проверяют согласованность)."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        self.attributes: dict[str, dict[str, list[str]]] = {}
        self.fail = False
        self.calls: list[tuple[str, dict[str, list[str] | None]]] = []
        self.credentials: set[str] = set()  # kc_id с заданным паролем (§20.9)

    async def _token(self) -> str:
        return "fake-token"

    async def has_password(self, kc_user_id: str) -> bool:
        return kc_user_id in self.credentials

    async def set_password(self, *, kc_user_id: str, password: str) -> None:
        if self.fail:
            raise RuntimeError("kc down")
        self.credentials.add(kc_user_id)

    async def update_user_attributes(
        self, kc_user_id: str, attributes: dict[str, list[str] | None]
    ) -> None:
        self.calls.append((kc_user_id, dict(attributes)))
        if self.fail:
            raise RuntimeError("kc down")
        attrs = self.attributes.setdefault(kc_user_id, {})
        for k, v in attributes.items():
            if v is None:
                attrs.pop(k, None)
            else:
                attrs[k] = v

    @classmethod
    def from_settings(cls) -> "FakeKCAdmin":
        return fake_kc_holder.kc


class _Holder:
    kc: FakeKCAdmin | None = None


fake_kc_holder = _Holder()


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
def phone_env(monkeypatch: pytest.MonkeyPatch) -> FakeKCAdmin:
    """MOCK-режим телефона + общий API-ключ + fake KC Admin."""
    s = get_settings()
    monkeypatch.setattr(s, "phone_mock", True)
    monkeypatch.setattr(s, "phone_verify_api_key", "test-key")
    monkeypatch.setattr(s, "keycloak_admin_client_secret", "kc-secret")
    monkeypatch.setattr(s, "phone_webhook_allowed_ips", "1.2.3.4")
    # свежий rate-limiter на тест (модульный — глобальное состояние)
    monkeypatch.setattr(phone_verify, "_rate_limiter", phone_verify.RateLimiter(5, 600))
    fake = FakeKCAdmin()
    fake_kc_holder.kc = fake
    monkeypatch.setattr(kc_admin_mod, "KeycloakAdminClient", FakeKCAdmin)
    return fake


class Actors:
    def __init__(self, alice: User, bob: User) -> None:
        self.alice = alice
        self.bob = bob

    def act_as(self, name: str) -> None:
        target_id: str = getattr(self, name).id

        async def _override(
            db: Annotated[AsyncSession, Depends(get_db)],
        ) -> User:
            user = await db.get(User, target_id)
            assert user is not None
            return user

        app.dependency_overrides[current_user] = _override


@pytest.fixture
async def actors(db: AsyncSession) -> Actors:
    a = Actors(
        alice=await upsert_user_by_sub(db, sub="sub-a", preferred_username="alice"),
        bob=await upsert_user_by_sub(db, sub="sub-b", preferred_username="bob"),
    )
    a.act_as("alice")
    return a


async def ac() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def start_bind(c: AsyncClient, phone: str) -> dict:
    r = await c.post("/api/v1/users/me/phone/verify", json={"phone": phone})
    assert r.status_code == 200, r.text
    return r.json()


# --- нормализация ---


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("79991234567", "79991234567"),
        ("89991234567", "79991234567"),
        ("+7 (999) 123-45-67", "79991234567"),
        ("7 (999) 123-45-67", "79991234567"),
    ],
)
def test_normalize_phone(raw: str, expected: str) -> None:
    assert normalize_phone(raw) == expected


@pytest.mark.parametrize("raw", ["12345", "99912345678", "812345678901", "abc", ""])
def test_normalize_phone_invalid(raw: str) -> None:
    from fastapi import HTTPException

    with pytest.raises(HTTPException):
        normalize_phone(raw)


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("9991234567", "79991234567"),  # 10 цифр — как в SPI
        ("8003330999", "78003330999"),
    ],
)
def test_normalize_phone_10_digits(raw: str, expected: str) -> None:
    assert normalize_phone(raw) == expected


# --- старт верификации (MOCK) ---


@pytest.mark.asyncio
async def test_start_verification_mock(db: AsyncSession, actors: Actors, phone_env: FakeKCAdmin) -> None:
    async with await ac() as c:
        out = await start_bind(c, "89991234567")
        assert out["verification_id"]
        assert out["call_number"] == "8 800 333-09-99"
        assert out["ttl"] == 180


@pytest.mark.asyncio
async def test_start_verification_rate_limit(db: AsyncSession, actors: Actors, phone_env: FakeKCAdmin) -> None:
    async with await ac() as c:
        for _ in range(5):
            await start_bind(c, "89991234567")
        r = await c.post("/api/v1/users/me/phone/verify", json={"phone": "89991234567"})
        assert r.status_code == 429


@pytest.mark.asyncio
async def test_phone_verify_503_when_not_configured(db: AsyncSession, actors: Actors) -> None:
    async with await ac() as c:
        r = await c.post("/api/v1/users/me/phone/verify", json={"phone": "79991234567"})
        assert r.status_code == 503


# --- SPI-интерфейс /api/verify/* (верхний уровень, X-Api-Key) ---


@pytest.mark.asyncio
async def test_spi_start_requires_api_key(db: AsyncSession, phone_env: FakeKCAdmin) -> None:
    async with await ac() as c:
        r = await c.post("/api/verify/start", json={"phone": "79991234567"})
        assert r.status_code == 403
        r = await c.post(
            "/api/verify/start",
            json={"phone": "79991234567"},
            headers={"X-Api-Key": "wrong"},
        )
        assert r.status_code == 403


@pytest.mark.asyncio
async def test_spi_start_and_status(db: AsyncSession, phone_env: FakeKCAdmin) -> None:
    async with await ac() as c:
        r = await c.post(
            "/api/verify/start",
            json={"phone": "79991234567", "session_ref": "kc-session"},
            headers={"X-Api-Key": "test-key"},
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["mock"] is True
        vid = body["verification_id"]
        r = await c.get(f"/api/verify/{vid}/status", headers={"X-Api-Key": "test-key"})
        assert r.status_code == 200
        assert r.json()["status"] == "pending"
        assert r.json()["phone_masked"].startswith("7***")
        r = await c.get("/api/verify/no-such/status", headers={"X-Api-Key": "test-key"})
        assert r.status_code == 404


@pytest.mark.asyncio
async def test_spi_status_lazy_expiry(db: AsyncSession, phone_env: FakeKCAdmin) -> None:
    from datetime import UTC, datetime, timedelta

    from app.models.phone_verification import PhoneVerification

    v = PhoneVerification(
        id="v1", key="k1", phone="79991234567", call_number="88003330999",
        status="pending", created_at=datetime.now(UTC),
        expires_at=datetime.now(UTC) - timedelta(seconds=1),
    )
    db.add(v)
    await db.commit()
    async with await ac() as c:
        r = await c.get("/api/verify/v1/status", headers={"X-Api-Key": "test-key"})
        assert r.json()["status"] == "expired"
        assert r.json()["ttl_left"] == 0


# --- вебхук ---


async def _webhook(c: AsyncClient, key: str, phone: str | None = "79991234567", ip: str = "1.2.3.4") -> object:
    payload: dict = {"key": key}
    if phone:
        payload["phone"] = phone
    return await c.post("/api/v1/phone/webhook", json=payload, headers={"X-Forwarded-For": ip})


@pytest.mark.asyncio
async def test_webhook_ip_allowlist(db: AsyncSession, phone_env: FakeKCAdmin) -> None:
    async with await ac() as c:
        r = await _webhook(c, "any", ip="9.9.9.9")
        assert r.status_code == 200  # JSON-ответ, success=false — не оракул
        assert r.json() == {"success": False, "message": "ip not allowed"}


@pytest.mark.asyncio
async def test_webhook_verifies_and_is_idempotent(db: AsyncSession, actors: Actors, phone_env: FakeKCAdmin) -> None:
    async with await ac() as c:
        out = await start_bind(c, "89991234567")
        vid, key = out["verification_id"], None
        # в MOCK ключ сгенерирован нами — берём из БД
        from app.models.phone_verification import PhoneVerification
        from sqlalchemy import select

        v = (await db.scalars(select(PhoneVerification).where(PhoneVerification.id == vid))).one()
        key = v.key
        r = await _webhook(c, key)
        assert r.status_code == 200
        assert r.json() == {"success": True}
        # повторная доставка — идемпотентна
        r = await _webhook(c, key)
        assert r.json() == {"success": True, "duplicate": True}
        r = await c.get(f"/api/v1/users/me/phone/verify/{vid}")
        assert r.json()["status"] == "verified"


@pytest.mark.asyncio
async def test_webhook_phone_mismatch_403(db: AsyncSession, actors: Actors, phone_env: FakeKCAdmin) -> None:
    async with await ac() as c:
        out = await start_bind(c, "89991234567")
        from app.models.phone_verification import PhoneVerification
        from sqlalchemy import select

        v = (await db.scalars(select(PhoneVerification).where(PhoneVerification.id == out["verification_id"]))).one()
        r = await _webhook(c, v.key, phone="79990001122")
        assert r.status_code == 403
        r = await c.get(f"/api/v1/users/me/phone/verify/{out['verification_id']}")
        assert r.json()["status"] == "pending"  # не подтверждён


# --- bind/unbind ---


@pytest.mark.asyncio
async def test_bind_flow(db: AsyncSession, actors: Actors, phone_env: FakeKCAdmin) -> None:
    async with await ac() as c:
        out = await start_bind(c, "89991234567")
        from app.models.phone_verification import PhoneVerification
        from sqlalchemy import select

        v = (await db.scalars(select(PhoneVerification).where(PhoneVerification.id == out["verification_id"]))).one()
        # bind до вебхука — 409
        r = await c.post("/api/v1/users/me/phone/bind", json={"verification_id": out["verification_id"]})
        assert r.status_code == 409
        await _webhook(c, v.key)
        r = await c.post("/api/v1/users/me/phone/bind", json={"verification_id": out["verification_id"]})
        assert r.status_code == 200, r.text
        me = r.json()
        assert me["phone"] == "79991234567"
        assert me["phone_verified_at"] is not None
        assert me["phone_visibility"] == "hidden"
        # KC-атрибут синхронизирован
        assert fake_kc_holder.kc is not None
        assert fake_kc_holder.kc.attributes["sub-a"]["phoneNumber"] == ["79991234567"]


@pytest.mark.asyncio
async def test_bind_foreign_verification_404(db: AsyncSession, actors: Actors, phone_env: FakeKCAdmin) -> None:
    async with await ac() as c:
        out = await start_bind(c, "89991234567")
        actors.act_as("bob")
        r = await c.post("/api/v1/users/me/phone/bind", json={"verification_id": out["verification_id"]})
        assert r.status_code == 404


@pytest.mark.asyncio
async def test_bind_phone_taken_409(db: AsyncSession, actors: Actors, phone_env: FakeKCAdmin) -> None:
    from app.models.phone_verification import PhoneVerification
    from sqlalchemy import select

    async with await ac() as c:
        out = await start_bind(c, "89991234567")
        v = (await db.scalars(select(PhoneVerification).where(PhoneVerification.id == out["verification_id"]))).one()
        await _webhook(c, v.key)
    # bob привязывает тот же номер напрямую в БД (симуляция «уже занят»)
    bob = await db.get(User, actors.bob.id)
    assert bob is not None
    bob.phone = "79991234567"
    bob.phone_verified_at = bob.created_at
    await db.commit()
    actors.act_as("alice")
    async with await ac() as c:
        r = await c.post("/api/v1/users/me/phone/bind", json={"verification_id": out["verification_id"]})
        assert r.status_code == 409


@pytest.mark.asyncio
async def test_kc_failure_keeps_db_consistent(db: AsyncSession, actors: Actors, phone_env: FakeKCAdmin) -> None:
    from app.models.phone_verification import PhoneVerification
    from sqlalchemy import select

    async with await ac() as c:
        out = await start_bind(c, "89991234567")
        v = (await db.scalars(select(PhoneVerification).where(PhoneVerification.id == out["verification_id"]))).one()
        await _webhook(c, v.key)
        assert fake_kc_holder.kc is not None
        fake_kc_holder.kc.fail = True
        r = await c.post("/api/v1/users/me/phone/bind", json={"verification_id": out["verification_id"]})
        assert r.status_code == 502
        me = (await c.get("/api/v1/users/me")).json()
        assert me["phone"] is None  # откат — KC-атрибут и БД согласованы
        fake_kc_holder.kc.fail = False
        r = await c.post("/api/v1/users/me/phone/bind", json={"verification_id": out["verification_id"]})
        assert r.status_code == 200


@pytest.mark.asyncio
async def test_unbind(db: AsyncSession, actors: Actors, phone_env: FakeKCAdmin) -> None:
    from app.models.phone_verification import PhoneVerification
    from sqlalchemy import select

    async with await ac() as c:
        out = await start_bind(c, "89991234567")
        v = (await db.scalars(select(PhoneVerification).where(PhoneVerification.id == out["verification_id"]))).one()
        await _webhook(c, v.key)
        await c.post("/api/v1/users/me/phone/bind", json={"verification_id": out["verification_id"]})
        # Guard §20.9: без пароля отвязывать нельзя (останется без способов входа)
        r = await c.delete("/api/v1/users/me/phone")
        assert r.status_code == 409
        assert fake_kc_holder.kc is not None
        fake_kc_holder.kc.credentials.add("sub-a")  # пароль задан → отвязка ок
        r = await c.delete("/api/v1/users/me/phone")
        assert r.status_code == 200
        assert r.json()["phone"] is None
        assert fake_kc_holder.kc is not None
        assert "phoneNumber" not in fake_kc_holder.kc.attributes.get("sub-a", {})
        # повторная отвязка — 404
        r = await c.delete("/api/v1/users/me/phone")
        assert r.status_code == 404


# --- приватность ---


@pytest.mark.asyncio
async def test_search_response_has_no_phone_fields(db: AsyncSession, actors: Actors, phone_env: FakeKCAdmin) -> None:
    from app.models.phone_verification import PhoneVerification
    from sqlalchemy import select

    async with await ac() as c:
        out = await start_bind(c, "89991234567")
        v = (await db.scalars(select(PhoneVerification).where(PhoneVerification.id == out["verification_id"]))).one()
        await _webhook(c, v.key)
        await c.post("/api/v1/users/me/phone/bind", json={"verification_id": out["verification_id"]})
    actors.act_as("bob")
    async with await ac() as c:
        r = await c.get("/api/v1/users?q=alice")
        assert r.status_code == 200
        for u in r.json():
            assert "phone" not in u
            assert "phone_visibility" not in u


@pytest.mark.asyncio
async def test_patch_me_phone_visibility(db: AsyncSession, actors: Actors) -> None:
    async with await ac() as c:
        r = await c.patch("/api/v1/users/me", json={"phone_visibility": "visible"})
        assert r.status_code == 200
        assert r.json()["phone_visibility"] == "visible"
        r = await c.patch("/api/v1/users/me", json={"phone_visibility": "public"})
        assert r.status_code == 422


# --- simulate (MOCK) ---


@pytest.mark.asyncio
async def test_dev_simulate(db: AsyncSession, actors: Actors, phone_env: FakeKCAdmin) -> None:
    async with await ac() as c:
        out = await start_bind(c, "89991234567")
        r = await c.post(
            "/api/v1/phone/dev/simulate",
            json={"verification_id": out["verification_id"]},
            headers={"X-Api-Key": "test-key"},
        )
        assert r.status_code == 200
        assert r.json()["status"] == "verified"
        # без X-Api-Key — 403
        r = await c.post("/api/v1/phone/dev/simulate", json={"verification_id": out["verification_id"]})
        assert r.status_code == 403
