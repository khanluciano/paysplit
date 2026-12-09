"""Index transactions.provider_reference (webhook lookups by transfer reference).

Revision ID: 20261209_12
Revises: 20261209_11
Create Date: 2026-12-09
"""
from typing import Sequence, Union

from alembic import op

revision: str = "20261209_12"
down_revision: Union[str, None] = "20261209_11"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index("ix_transactions_provider_reference", "transactions", ["provider_reference"])


def downgrade() -> None:
    op.drop_index("ix_transactions_provider_reference", table_name="transactions")
