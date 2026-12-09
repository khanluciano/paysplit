"""Record an incoming salary: ledger credit + transaction + audit + notification, atomically and exactly once.

Both entry points use this one function:
  * the Paystack ``charge.success`` webhook (source = PAYSTACK)
  * the sandbox simulation endpoint        (source = SANDBOX)
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.audit import record_audit
from app.models.ledger import Account, AccountType, JournalEntry
from app.models.payment import Transaction
from app.models.user import Notification, User
from app.providers.email import email_provider
from app.services.ledger_service import (
    DuplicateJournalEntryError,
    LedgerPosting,
    get_account_balance_kobo,
    post_journal_entry,
)

SYSTEM_FUNDING_ACCOUNT_NUMBER = "SYS-FUNDING-NGN"
CLEARING_ACCOUNT_NUMBER = "SYS-CLEARING-NGN"
SALARY_KIND = "SALARY_INFLOW"
MAX_REFERENCE_LENGTH = 100


class SalaryAccountMissing(Exception):
    """The user has no SALARY ledger account (should never happen for a registered user)."""


@dataclass(frozen=True)
class SalaryResult:
    status: str  # "posted" | "duplicate"
    transaction_id: uuid.UUID | None
    reference: str
    salary_balance_kobo: int


def paystack_ledger_reference(provider_reference: str) -> str:
    return f"paystack:charge.success:{provider_reference}"


def sandbox_ledger_reference(user_id: uuid.UUID, key: str) -> str:
    return f"sim:{user_id}:{key}"


def get_or_create_system_account(db: Session, account_type: AccountType, account_number: str) -> Account:
    """A single shared system account (not owned by any user). Race-safe."""
    stmt = select(Account).where(Account.account_number == account_number)
    account = db.scalar(stmt)
    if account is not None:
        return account
    try:
        with db.begin_nested():  # savepoint: a lost race must not poison the caller's transaction
            db.add(Account(user_id=None, account_type=account_type, account_number=account_number, currency="NGN"))
    except IntegrityError:
        pass  # another request created it first
    return db.scalar(stmt)  # type: ignore[return-value]


def get_or_create_system_funding_account(db: Session) -> Account:
    """The other side of every salary credit."""
    return get_or_create_system_account(db, AccountType.SYSTEM_FUNDING, SYSTEM_FUNDING_ACCOUNT_NUMBER)


def get_or_create_clearing_account(db: Session) -> Account:
    """Holds money that has left a salary account but is not yet delivered (pending bank transfers)."""
    return get_or_create_system_account(db, AccountType.CLEARING, CLEARING_ACCOUNT_NUMBER)


def ledger_reference_exists(db: Session, reference: str) -> bool:
    return db.scalar(select(JournalEntry.id).where(JournalEntry.reference == reference)) is not None


def _existing_transaction_id(db: Session, reference: str) -> uuid.UUID | None:
    return db.scalar(select(Transaction.id).where(Transaction.reference == reference))


def salary_balance_kobo(db: Session, user_id: uuid.UUID) -> int:
    account = db.scalar(select(Account).where(Account.user_id == user_id, Account.account_type == AccountType.SALARY))
    return get_account_balance_kobo(db, account.id) if account else 0


def record_salary_inflow(
    db: Session,
    *,
    user: User,
    amount_kobo: int,
    ledger_reference: str,
    source: str,
    provider_reference: str | None = None,
) -> SalaryResult:
    """Credit `amount_kobo` to the user's salary account exactly once per `ledger_reference`.

    Money that has really arrived is always recorded, whatever the user's KYC status;
    KYC gates *spending* it (Story 10), not receiving it.
    """
    if not isinstance(amount_kobo, int) or isinstance(amount_kobo, bool) or amount_kobo <= 0:
        raise ValueError("amount_kobo must be a positive integer")
    if len(ledger_reference) > MAX_REFERENCE_LENGTH:
        raise ValueError("reference is too long")

    if ledger_reference_exists(db, ledger_reference):
        return SalaryResult("duplicate", _existing_transaction_id(db, ledger_reference), ledger_reference, salary_balance_kobo(db, user.id))

    salary = db.scalar(select(Account).where(Account.user_id == user.id, Account.account_type == AccountType.SALARY))
    if salary is None:
        raise SalaryAccountMissing(str(user.id))
    funding = get_or_create_system_funding_account(db)
    sandbox = source == "SANDBOX"

    try:
        entry = post_journal_entry(
            db,
            reference=ledger_reference,
            description="Salary received (sandbox simulation)" if sandbox else "Salary received",
            postings=[
                LedgerPosting(account_id=funding.id, entry_type="DEBIT", amount_kobo=amount_kobo),
                LedgerPosting(account_id=salary.id, entry_type="CREDIT", amount_kobo=amount_kobo),
            ],
        )
        txn = Transaction(
            user_id=user.id,
            journal_entry_id=entry.id,
            reference=ledger_reference,
            provider_reference=provider_reference,
            kind=SALARY_KIND,
            destination_label="Salary Account",
            category="Salary",
            status="Success",
            amount_kobo=amount_kobo,
            signed_display_kobo=amount_kobo,
            note="Sandbox simulation - not a live salary receipt" if sandbox else "Salary received via dedicated account",
        )
        db.add(txn)
        db.add(
            Notification(
                user_id=user.id,
                title="Salary received" + (" (sandbox)" if sandbox else ""),
                body=f"NGN {amount_kobo // 100:,}.{amount_kobo % 100:02d} was credited to your salary account.",
                link_to="/dashboard",
            )
        )
        record_audit(
            db, "SALARY_RECEIVED", user.id, entity_type="TRANSACTION", entity_id=txn.id,
            metadata_json={"amountKobo": amount_kobo, "source": source, "reference": ledger_reference},
        )
        db.commit()
    except (DuplicateJournalEntryError, IntegrityError):
        db.rollback()  # a concurrent identical delivery won the race; the unique reference decided
        return SalaryResult("duplicate", _existing_transaction_id(db, ledger_reference), ledger_reference, salary_balance_kobo(db, user.id))

    return SalaryResult("posted", txn.id, ledger_reference, salary_balance_kobo(db, user.id))


async def send_salary_email(to_email: str, amount_kobo: int, sandbox: bool = False) -> None:
    """Background task: email delivery is best-effort and must never delay or fail the credit."""
    try:
        await email_provider.send_salary_received_email(to_email, amount_kobo, sandbox=sandbox)
    except Exception:  # noqa: BLE001 - the money is already safely recorded
        pass


def wants_salary_email(user: User) -> bool:
    return bool((user.notification_prefs or {}).get("email", {}).get("salaryReceived", True))
