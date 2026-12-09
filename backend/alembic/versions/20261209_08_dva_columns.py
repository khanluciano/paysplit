"""Add Paystack customer code + DVA status to users; make DVA numbers unique.

Revision ID: 20261209_08
Revises: 20261209_07
Create Date: 2026-12-09
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20261209_08"
down_revision: Union[str, None] = "20261209_07"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("paystack_customer_code", sa.String(length=64), nullable=True))
    op.add_column("users", sa.Column("dva_status", sa.String(length=16), server_default="NOT_REQUESTED", nullable=False))
    op.create_unique_constraint("uq_users_paystack_customer_code", "users", ["paystack_customer_code"])
    # One dedicated account number can never belong to two users (NULLs are allowed many times).
    op.create_unique_constraint("uq_users_dva_account_number", "users", ["dva_account_number"])


def downgrade() -> None:
    op.drop_constraint("uq_users_dva_account_number", "users", type_="unique")
    op.drop_constraint("uq_users_paystack_customer_code", "users", type_="unique")
    op.drop_column("users", "dva_status")
    op.drop_column("users", "paystack_customer_code")
