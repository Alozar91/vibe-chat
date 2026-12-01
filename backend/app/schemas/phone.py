"""API-контракты телефона (обратный Flash Call, §20)."""

from pydantic import BaseModel, Field


class PhoneVerifyStartIn(BaseModel):
    """POST /users/me/phone/verify — нормализация на сервисе (422 при мусоре)."""

    phone: str = Field(min_length=5, max_length=32)


class PhoneVerifyStartOut(BaseModel):
    verification_id: str
    call_number: str  # отформатированный для показа: 8 800 XXX-XX-XX
    ttl: int


class PhoneVerifyStatusOut(BaseModel):
    verification_id: str
    status: str  # pending | verified | expired
    call_number: str
    ttl_left: int


class PhoneBindIn(BaseModel):
    verification_id: str


class SpiStartIn(BaseModel):
    """Тело от SPI (VerificationClient.start): phone обязателен."""

    phone: str = Field(min_length=5, max_length=32)
    session_ref: str | None = None


class SpiStartOut(BaseModel):
    verification_id: str
    call_number: str
    ttl: int
    mock: bool


class SpiStatusOut(BaseModel):
    verification_id: str
    status: str
    phone_masked: str
    ttl_left: int


class SimulateIn(BaseModel):
    """[только MOCK] Имитация звонка пользователя (webhook-эквивалент)."""

    verification_id: str | None = None
    phone: str | None = None
