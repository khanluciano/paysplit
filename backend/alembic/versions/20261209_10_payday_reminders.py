"""Create payday_reminders (dedupes scheduler reminders).

Revision ID: 20261209_10
Revises: 20261209_09
Create Date: 2026-12-09
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20261209_10"
down_revision: Union[str, None] = "20261209_09"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "payday_reminders",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("pay_cycle", sa.String(length=7), nullable=False),
        sa.Column("kind", sa.String(length=12), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", "pay_cycle", "kind", name="uq_payday_reminder"),
    )
    op.create_index("ix_payday_reminders_user_id", "payday_reminders", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_payday_reminders_user_id", table_name="payday_reminders")
    op.drop_table("payday_reminders")
