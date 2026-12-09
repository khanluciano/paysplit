"""Add profile, salary baseline, notification prefs, and notifications table.

Revision ID: 20261209_02
Revises: 20261209_01
Create Date: 2026-12-09
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20261209_02"
down_revision: Union[str, None] = "20261209_01"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("account_code", sa.String(length=24), nullable=True))
    op.add_column("users", sa.Column("country", sa.String(length=8), server_default="NG", nullable=False))
    op.add_column("users", sa.Column("phone", sa.String(length=32), server_default="", nullable=False))
    op.add_column("users", sa.Column("kyc_id_type", sa.String(length=16), nullable=True))
    op.add_column("users", sa.Column("kyc_last4", sa.String(length=8), nullable=True))
    op.add_column("users", sa.Column("tier_label", sa.String(length=40), server_default="Tier 0 (Unverified)", nullable=False))
    op.add_column("users", sa.Column("dva_bank_name", sa.String(length=120), server_default="Providus Bank / PaySplit", nullable=False))
    op.add_column("users", sa.Column("dva_account_number", sa.String(length=34), nullable=True))
    op.add_column("users", sa.Column("dva_account_name", sa.String(length=160), server_default="", nullable=False))
    op.add_column("users", sa.Column("employer_name", sa.String(length=160), server_default="", nullable=False))
    op.add_column("users", sa.Column("monthly_salary_kobo", sa.BigInteger(), server_default="0", nullable=False))
    op.add_column("users", sa.Column("expected_payday_day", sa.Integer(), server_default="25", nullable=False))
    op.add_column("users", sa.Column("onboarding_wizard_completed", sa.Boolean(), server_default=sa.false(), nullable=False))
    op.add_column(
        "users",
        sa.Column(
            "notification_prefs",
            sa.JSON(),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
    )
    op.create_unique_constraint("uq_users_account_code", "users", ["account_code"])

    op.create_table(
        "notifications",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("title", sa.String(length=160), nullable=False),
        sa.Column("body", sa.String(length=500), nullable=False),
        sa.Column("read", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("link_to", sa.String(length=160), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_notifications_user_id", "notifications", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_notifications_user_id", table_name="notifications")
    op.drop_table("notifications")
    op.drop_constraint("uq_users_account_code", "users", type_="unique")
    op.drop_column("users", "notification_prefs")
    op.drop_column("users", "onboarding_wizard_completed")
    op.drop_column("users", "expected_payday_day")
    op.drop_column("users", "monthly_salary_kobo")
    op.drop_column("users", "employer_name")
    op.drop_column("users", "dva_account_name")
    op.drop_column("users", "dva_account_number")
    op.drop_column("users", "dva_bank_name")
    op.drop_column("users", "tier_label")
    op.drop_column("users", "kyc_last4")
    op.drop_column("users", "kyc_id_type")
    op.drop_column("users", "phone")
    op.drop_column("users", "country")
    op.drop_column("users", "account_code")
