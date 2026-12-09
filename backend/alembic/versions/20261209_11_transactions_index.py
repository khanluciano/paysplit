"""Index transactions by (user_id, created_at) for fast, paginated history.

Revision ID: 20261209_11
Revises: 20261209_10
Create Date: 2026-12-09
"""
from typing import Sequence, Union

from alembic import op

revision: str = "20261209_11"
down_revision: Union[str, None] = "20261209_10"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index("ix_transactions_user_created", "transactions", ["user_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_transactions_user_created", table_name="transactions")
