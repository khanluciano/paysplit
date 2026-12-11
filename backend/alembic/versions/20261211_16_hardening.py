"""Hardening: email-code attempt cap, and database-level ledger protection.

* email_verification_codes.attempts: five wrong guesses burn a code (like password-reset and MFA codes).
* ledger_lines.amount_kobo must be positive (CHECK).
* PostgreSQL only: ledger lines and journal entries can never be updated or deleted, so "entries are never edited in
  place" holds even if application code has a bug or someone connects with a SQL client.

Revision ID: 20261211_16
Revises: 20261209_15
Create Date: 2026-12-11
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261211_16"
down_revision: Union[str, None] = "20261209_15"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("email_verification_codes", sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"))
    op.create_check_constraint("ck_ledger_lines_amount_positive", "ledger_lines", "amount_kobo > 0")
    if op.get_bind().dialect.name == "postgresql":
        op.execute(
            """
            CREATE OR REPLACE FUNCTION paysplit_ledger_is_append_only() RETURNS trigger AS $$
            BEGIN
                RAISE EXCEPTION 'The ledger is append-only: % on % is not allowed', TG_OP, TG_TABLE_NAME;
            END;
            $$ LANGUAGE plpgsql;
            """
        )
        for table in ("ledger_lines", "journal_entries"):
            op.execute(
                f"CREATE TRIGGER {table}_append_only BEFORE UPDATE OR DELETE ON {table} "
                "FOR EACH ROW EXECUTE FUNCTION paysplit_ledger_is_append_only();"
            )


def downgrade() -> None:
    if op.get_bind().dialect.name == "postgresql":
        for table in ("ledger_lines", "journal_entries"):
            op.execute(f"DROP TRIGGER IF EXISTS {table}_append_only ON {table};")
        op.execute("DROP FUNCTION IF EXISTS paysplit_ledger_is_append_only();")
    op.drop_constraint("ck_ledger_lines_amount_positive", "ledger_lines", type_="check")
    op.drop_column("email_verification_codes", "attempts")
