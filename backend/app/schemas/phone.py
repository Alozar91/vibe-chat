"""API-контракты телефона (обратный Flash Call, §20)."""

from pydantic import BaseModel, ConfigDict, Field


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


# --- Регистрация по номеру (§20.8) ---


class RegisterPhoneStartIn(BaseModel):
    """POST /auth/register/phone/start: инвайт обязателен в закрытом режиме."""

    model_config = ConfigDict(extra="forbid")

    phone: str = Field(min_length=5, max_length=32)
    invite_code: str | None = None


class RegisterPhoneCompleteIn(BaseModel):
    """POST /auth/register/phone/complete: verified-верификация → аккаунт."""

    model_config = ConfigDict(extra="forbid")

    verification_id: str
    display_name: str | None = Field(default=None, min_length=1, max_length=255)
    invite_code: str | None = None
