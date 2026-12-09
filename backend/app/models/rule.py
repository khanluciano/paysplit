from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, UniqueConstraint, Uuid, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class SplitRule(Base):
    """A user's instruction: send X to one destination, in a given priority order.

    The database enforces "at most one rule per destination": the unique constraints on the
    wallet and beneficiary columns reject a second rule even under concurrent requests
    (NULLs are not considered equal, so many rules can point at the *other* kind of destination).
    """

    __tablename__ = "split_rules"
    __table_args__ = (
        UniqueConstraint("target_wallet_id", name="uq_split_rules_wallet"),
        UniqueConstraint("beneficiary_id", name="uq_split_rules_beneficiary"),
        CheckConstraint(
            "(destination_type = 'WALLET' AND target_wallet_id IS NOT NULL AND beneficiary_id IS NULL) OR "
            "(destination_type = 'BENEFICIARY' AND beneficiary_id IS NOT NULL AND target_wallet_id IS NULL)",
            name="ck_split_rules_one_destination",
        ),
        CheckConstraint(
            "(rule_type = 'FIXED_KOBO' AND value > 0) OR (rule_type = 'PERCENT_OF_SALARY' AND value BETWEEN 1 AND 100)",
            name="ck_split_rules_value",
        ),
        CheckConstraint("priority BETWEEN 1 AND 10", name="ck_split_rules_priority"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    priority: Mapped[int] = mapped_column(Integer, nullable=False)
    rule_type: Mapped[str] = mapped_column(String(24), nullable=False)
    value: Mapped[int] = mapped_column(BigInteger, nullable=False)  # kobo, or integer percent
    destination_type: Mapped[str] = mapped_column(String(12), nullable=False)
    target_wallet_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("wallets.id", ondelete="CASCADE"), nullable=True
    )
    beneficiary_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("beneficiaries.id", ondelete="CASCADE"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(8), default="DRAFT", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class SplitExecution(Base):
    """One run of a user's rules against salary money. Immutable history (FR-20)."""

    __tablename__ = "split_executions"
    __table_args__ = (
        # At most ONE automatic run per user per pay cycle, enforced by the database (FR-28).
        # Manual "Run Now" runs are unrestricted (each has its own unique source_reference).
        Index(
            "uq_split_exec_auto_per_cycle",
            "user_id",
            "pay_cycle",
            unique=True,
            postgresql_where=text("trigger_type = 'AUTOMATIC'"),
            sqlite_where=text("trigger_type = 'AUTOMATIC'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    trigger_type: Mapped[str] = mapped_column(String(12), nullable=False)  # AUTOMATIC | MANUAL | ADMIN_TEST
    source_reference: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    pay_cycle: Mapped[str] = mapped_column(String(7), nullable=False)  # "YYYY-MM" (Africa/Lagos)
    salary_amount_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    total_wallets_kobo: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    total_beneficiaries_kobo: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    remaining_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)  # Successful|Partially Completed|Failed|Pending
    initiated_by_admin_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    journal_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("journal_entries.id", ondelete="RESTRICT"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False, index=True)


class SplitExecutionItem(Base):
    """One rule's outcome inside a run, with snapshots so history survives rule/destination edits or deletion."""

    __tablename__ = "split_execution_items"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    execution_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("split_executions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    rule_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("split_rules.id", ondelete="SET NULL"), nullable=True, index=True
    )
    rule_name_snapshot: Mapped[str] = mapped_column(String(120), nullable=False)
    destination_type_snapshot: Mapped[str] = mapped_column(String(12), nullable=False)
    destination_label_snapshot: Mapped[str] = mapped_column(String(200), nullable=False)
    priority_snapshot: Mapped[int] = mapped_column(Integer, nullable=False)
    requested_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    actual_kobo: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(10), nullable=False)  # Success | Pending | Failed | Skipped
    skip_or_fail_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    available_kobo: Mapped[int | None] = mapped_column(BigInteger, nullable=True)  # funds left when it was evaluated
    transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("transactions.id", ondelete="SET NULL"), nullable=True
    )


class SplitExecutionSource(Base):
    """Which incoming payment(s) a run consumed. UNIQUE transaction_id: a payment can be split only once."""

    __tablename__ = "split_execution_sources"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    execution_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("split_executions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    transaction_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("transactions.id", ondelete="RESTRICT"), unique=True, nullable=False
    )
    amount_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
