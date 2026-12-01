"""phone verification (обратный Flash Call, §20)

Revision ID: f3a7c4e91b20
Revises: a3f9c2d81e47
Create Date: 2026-12-01 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f3a7c4e91b20"
down_revision: str | None = "a3f9c2d81e47"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Телефон (Docs/concept.md §20): номер — только для авторизации,
    # скрыт по умолчанию; phone UNIQUE среди привязанных (partial index).
    op.add_column("users", sa.Column("phone", sa.String(16), nullable=True))
    op.add_column(
        "users",
        sa.Column("phone_verified_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "users",
        sa.Column(
            "phone_visibility",
            sa.String(16),
            nullable=False,
            server_default="hidden",
        ),
    )
    op.create_index(
        "ix_users_phone_unique", "users", ["phone"], unique=True,
        postgresql_where=sa.text("phone IS NOT NULL"),
        sqlite_where=sa.text("phone IS NOT NULL"),
    )
    op.create_table(
        "phone_verifications",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("key", sa.String(64), nullable=False, unique=True, index=True),
        sa.Column("phone", sa.String(16), nullable=False, index=True),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("session_ref", sa.String(255), nullable=True),
        sa.Column("call_number", sa.String(32), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("phone_verifications")
    op.drop_index("ix_users_phone_unique", table_name="users")
    op.drop_column("users", "phone_visibility")
    op.drop_column("users", "phone_verified_at")
    op.drop_column("users", "phone")
