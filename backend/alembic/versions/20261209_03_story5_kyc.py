"""Create kyc_verifications table for Didit and mock KYC sessions.

Revision ID: 20261209_03
Revises: 20261209_02
Create Date: 2026-12-09
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20261209_03"
down_revision: Union[str, None] = "20261209_02"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "kyc_verifications",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True, nullable=False),
        sa.Column("user_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("session_id", sa.String(length=120), nullable=False),
        sa.Column("session_url", sa.String(length=500), nullable=True),
        sa.Column("normalized_status", sa.String(length=32), server_default="IN_PROGRESS", nullable=False),
        sa.Column("raw_status", sa.String(length=64), server_default="Not Started", nullable=False),
        sa.Column("id_type", sa.String(length=16), nullable=True),
        sa.Column("id_last4", sa.String(length=8), nullable=True),
        sa.Column("reason", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("session_id", name="uq_kyc_verifications_session_id"),
    )
    op.create_index("ix_kyc_verifications_user_id", "kyc_verifications", ["user_id"])
    op.create_index("ix_kyc_verifications_session_id", "kyc_verifications", ["session_id"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_kyc_verifications_session_id", table_name="kyc_verifications")
    op.drop_index("ix_kyc_verifications_user_id", table_name="kyc_verifications")
    op.drop_table("kyc_verifications")
