"""Верификация владения номером телефона (обратный Flash Call, §20 концепции).

Одна строка = одна попытка «позвоните на номер …». user_id NOT NULL — верификация,
начатая из профиля (привязка номера); NULL — начатая SPI при входе по телефону
(пользователь ещё неизвестен, его найдёт SPI по KC-атрибуту phoneNumber).
"""

from datetime import datetime

from app.db.base import Base
from sqlalchemy import DateTime, ForeignKey, String, func
from sqlalchemy.orm import Mapped, mapped_column


class PhoneVerification(Base):
    __tablename__ = "phone_verifications"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    # Ключ из ответа Plusofon call-to-auth (MOCK — сгенерированный, префикс mock-);
    # по нему вебхук находит верификацию. UNIQUE — ключ одноразовый по построению.
    key: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    # Нормализованный номер: 11 цифр, ведущая 7 (формат нормализации SPI, §20.4)
    phone: Mapped[str] = mapped_column(String(16), index=True)
    user_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("users.id"), nullable=True
    )
    session_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    call_number: Mapped[str] = mapped_column(String(32))
    # pending → verified (вебхук/simulate) | expired (лениво при чтении)
    status: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
