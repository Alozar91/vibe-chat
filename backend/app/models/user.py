"""Модель пользователя (Docs/concept.md §6)."""

from datetime import datetime

from app.db.base import Base
from sqlalchemy import Boolean, DateTime, String, func
from sqlalchemy.orm import Mapped, mapped_column


class User(Base):
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    keycloak_sub: Mapped[str | None] = mapped_column(String(36), unique=True, nullable=True, index=True)
    username: Mapped[str] = mapped_column(String(255), unique=True)
    display_name: Mapped[str] = mapped_column(String(255))
    # Персональные данные — только в системе (§5), из JWT-клеймов не берутся
    first_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    email: Mapped[str | None] = mapped_column(String(320), nullable=True)
    avatar_file_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    is_bot: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    is_platform_admin: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    time_display: Mapped[str] = mapped_column(String(20), default="browser", server_default="browser")
    timezone: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Телефон (§20): только для авторизации, скрыт по умолчанию; формат —
    # нормализация SPI (11 цифр, ведущая 7); UNIQUE среди привязанных (partial).
    phone: Mapped[str | None] = mapped_column(String(16), nullable=True)
    phone_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    phone_visibility: Mapped[str] = mapped_column(String(16), default="hidden", server_default="hidden")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
