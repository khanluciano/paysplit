"""Create split_executions, split_execution_items, split_execution_sources.

Revision ID: 20261209_09
Revises: 20261209_08
Create Date: 2026-12-09
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20261209_09"
down_revision: Union[str, None] = "20261209_08"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "split_executions",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("trigger_type", sa.String(length=12), nullable=False),
        sa.Column("source_reference", sa.String(length=100), nullable=False),
        sa.Column("pay_cycle", sa.String(length=7), nullable=False),
        sa.Column("salary_amount_kobo", sa.BigInteger(), nullable=False),
        sa.Column("total_wallets_kobo", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("total_beneficiaries_kobo", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("remaining_kobo", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("initiated_by_admin_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("journal_entry_id", sa.Uuid(as_uuid=True), sa.ForeignKey("journal_entries.id", ondelete="RESTRICT"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("source_reference", name="uq_split_executions_source_reference"),
    )
    op.create_index("ix_split_executions_user_id", "split_executions", ["user_id"])
    op.create_index("ix_split_executions_created_at", "split_executions", ["created_at"])
    op.create_index(
        "uq_split_exec_auto_per_cycle", "split_executions", ["user_id", "pay_cycle"],
        unique=True, postgresql_where=sa.text("trigger_type = 'AUTOMATIC'"),
    )

    op.create_table(
        "split_execution_items",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("execution_id", sa.Uuid(as_uuid=True), sa.ForeignKey("split_executions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("rule_id", sa.Uuid(as_uuid=True), sa.ForeignKey("split_rules.id", ondelete="SET NULL"), nullable=True),
        sa.Column("rule_name_snapshot", sa.String(length=120), nullable=False),
        sa.Column("destination_type_snapshot", sa.String(length=12), nullable=False),
        sa.Column("destination_label_snapshot", sa.String(length=200), nullable=False),
        sa.Column("priority_snapshot", sa.Integer(), nullable=False),
        sa.Column("requested_kobo", sa.BigInteger(), nullable=False),
        sa.Column("actual_kobo", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("skip_or_fail_reason", sa.String(length=200), nullable=True),
        sa.Column("available_kobo", sa.BigInteger(), nullable=True),
        sa.Column("transaction_id", sa.Uuid(as_uuid=True), sa.ForeignKey("transactions.id", ondelete="SET NULL"), nullable=True),
    )
    op.create_index("ix_split_execution_items_execution_id", "split_execution_items", ["execution_id"])
    op.create_index("ix_split_execution_items_rule_id", "split_execution_items", ["rule_id"])

    op.create_table(
        "split_execution_sources",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("execution_id", sa.Uuid(as_uuid=True), sa.ForeignKey("split_executions.id", ondelete="CASCADE"), nullable=False),
        sa.Column("transaction_id", sa.Uuid(as_uuid=True), sa.ForeignKey("transactions.id", ondelete="RESTRICT"), nullable=False),
        sa.Column("amount_kobo", sa.BigInteger(), nullable=False),
        sa.UniqueConstraint("transaction_id", name="uq_split_sources_transaction"),
    )
    op.create_index("ix_split_execution_sources_execution_id", "split_execution_sources", ["execution_id"])


def downgrade() -> None:
    op.drop_index("ix_split_execution_sources_execution_id", table_name="split_execution_sources")
    op.drop_table("split_execution_sources")
    op.drop_index("ix_split_execution_items_rule_id", table_name="split_execution_items")
    op.drop_index("ix_split_execution_items_execution_id", table_name="split_execution_items")
    op.drop_table("split_execution_items")
    op.drop_index("uq_split_exec_auto_per_cycle", table_name="split_executions")
    op.drop_index("ix_split_executions_created_at", table_name="split_executions")
    op.drop_index("ix_split_executions_user_id", table_name="split_executions")
    op.drop_table("split_executions")
