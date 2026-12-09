import enum
import uuid
from datetime import datetime, timezone
from typing import List, Optional
from sqlalchemy import BigInteger, DateTime, Enum, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy import Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.core.database import Base


class AccountType(str, enum.Enum):
    SALARY = "SALARY"           # User's salary pay-in account
    SAVINGS_WALLET = "SAVINGS_WALLET" # User's internal savings target
    CLEARING = "CLEARING"       # System account for outbound transfers
    SYSTEM_FUNDING = "SYSTEM_FUNDING" # System offset for incoming salary credit


class LineEntryType(str, enum.Enum):
    DEBIT = "DEBIT"   # Increases asset/expense accounts or decreases liability
    CREDIT = "CREDIT" # Increases liability/equity accounts or decreases asset


class Account(Base):
    """
    Represents a monetary bucket (Salary account, Savings wallet, Clearing account).
    Balances are derived by summing debit and credit LedgerLines for this account's ID.
    """
    __tablename__ = "accounts"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=True, index=True
    )
    account_type: Mapped[AccountType] = mapped_column(Enum(AccountType), nullable=False)
    account_number: Mapped[str] = mapped_column(String(34), unique=True, nullable=False, index=True)
    currency: Mapped[str] = mapped_column(String(3), default="NGN", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    # Relationships
    ledger_lines: Mapped[List["LedgerLine"]] = relationship(
        "LedgerLine", back_populates="account", cascade="all, delete-orphan"
    )

    @property
    def derived_balance_kobo(self) -> int:
        """
        Calculates the derived balance in integer kobo directly from ledger lines.
        Never overwritten directly!
        """
        total = 0
        for line in self.ledger_lines:
            if line.entry_type == LineEntryType.CREDIT:
                total += line.amount_kobo
            elif line.entry_type == LineEntryType.DEBIT:
                total -= line.amount_kobo
        return total


class JournalEntry(Base):
    """
    An atomic financial transaction/event header (e.g. Salary Credit, Split Execution, Reversal).
    Every journal entry must contain balanced debit and credit ledger lines.
    """
    __tablename__ = "journal_entries"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    description: Mapped[str] = mapped_column(String(255), nullable=False)
    
    # Idempotency / Audit links (e.g. Paystack reference, split run ID)
    reference: Mapped[str] = mapped_column(String(100), unique=True, nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    # Relationships
    lines: Mapped[List["LedgerLine"]] = relationship(
        "LedgerLine", back_populates="journal_entry", cascade="all, delete-orphan"
    )


class LedgerLine(Base):
    """
    Individual debit/credit entries.
    IMMUTABLE: Entries are never edited in place!
    """
    __tablename__ = "ledger_lines"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    journal_entry_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("journal_entries.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    account_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    
    # INTEGER KOBO ONLY (Never floats!)
    amount_kobo: Mapped[int] = mapped_column(BigInteger, nullable=False)
    entry_type: Mapped[LineEntryType] = mapped_column(Enum(LineEntryType), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )

    # Relationships
    journal_entry: Mapped["JournalEntry"] = relationship("JournalEntry", back_populates="lines")
    account: Mapped["Account"] = relationship("Account", back_populates="ledger_lines")

    __table_args__ = (
        Index("idx_ledger_lines_account_created", "account_id", "created_at"),
    )
    