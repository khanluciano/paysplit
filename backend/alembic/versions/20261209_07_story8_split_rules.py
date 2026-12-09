"""Create split_rules table (one rule per destination, enforced by the database).

Revision ID: 20261209_07
Revises: 20261209_06
Create Date: 2026-12-09
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20261209_07"
down_revision: Union[str, None] = "20261209_06"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "split_rules",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("rule_type", sa.String(length=24), nullable=False),
        sa.Column("value", sa.BigInteger(), nullable=False),
        sa.Column("destination_type", sa.String(length=12), nullable=False),
        sa.Column("target_wallet_id", sa.Uuid(as_uuid=True), sa.ForeignKey("wallets.id", ondelete="CASCADE"), nullable=True),
        sa.Column("beneficiary_id", sa.Uuid(as_uuid=True), sa.ForeignKey("beneficiaries.id", ondelete="CASCADE"), nullable=True),
        sa.Column("status", sa.String(length=8), server_default="DRAFT", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("target_wallet_id", name="uq_split_rules_wallet"),
        sa.UniqueConstraint("beneficiary_id", name="uq_split_rules_beneficiary"),
        sa.CheckConstraint(
            "(destination_type = 'WALLET' AND target_wallet_id IS NOT NULL AND beneficiary_id IS NULL) OR "
            "(destination_type = 'BENEFICIARY' AND beneficiary_id IS NOT NULL AND target_wallet_id IS NULL)",
            name="ck_split_rules_one_destination",
        ),
        sa.CheckConstraint(
            "(rule_type = 'FIXED_KOBO' AND value > 0) OR (rule_type = 'PERCENT_OF_SALARY' AND value BETWEEN 1 AND 100)",
            name="ck_split_rules_value",
        ),
        sa.CheckConstraint("priority BETWEEN 1 AND 10", name="ck_split_rules_priority"),
    )
    op.create_index("ix_split_rules_user_id", "split_rules", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_split_rules_user_id", table_name="split_rules")
    op.drop_table("split_rules")
