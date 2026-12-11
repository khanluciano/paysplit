"""Pay beneficiaries by real bank transfer (Story 14, FR-28, PRD 9.2 / 11.2).

The life of one payout
----------------------
1. A split run (Story 10) moves the money salary -> CLEARING and records a *Pending* BENEFICIARY_PAYOUT transaction.
2. ``process_payout`` sends it: recipient -> transfer -> (finish OTP in test mode). The Paystack *reference* is derived
   from the transaction id, so it is the same on every attempt and can never produce a second payment.
3. The result arrives immediately or later by webhook / reconciliation:
     success  -> CLEARING -> PAYOUTS            (money has left the platform)
     failed   -> CLEARING -> salary account     (money comes back; the old entry is never edited)
     reversed -> PAYOUTS  -> salary account     (a transfer that succeeded is returned by the bank)
4. A finished transaction never changes again, except Success -> Reversed (a real bank event).

Anything uncertain (timeouts, 5xx, an unknown status) leaves the payout Pending. Before ever retrying we ask Paystack
whether the reference already exists, so an uncertain answer can never double-pay.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.audit import record_audit
from app.core.config import get_settings
from app.models.ledger import Account, AccountType
from app.models.payment import Beneficiary, Transaction
from app.models.rule import SplitExecution, SplitExecutionItem
from app.models.user import Notification, User
from app.providers.paystack import (
    ProviderError,
    TransferNotFound,
    TransferProvider,
    TransferRejected,
    TransferResult,
)
from app.services.ledger_service import DuplicateJournalEntryError, LedgerPosting, post_journal_entry
from app.services.salary_service import get_or_create_clearing_account, get_or_create_system_account
from app.services.split_service import execution_status_from_items, salary_account

PAYOUTS_ACCOUNT_NUMBER = "SYS-PAYOUTS-NGN"
PAYOUT_KIND = "BENEFICIARY_PAYOUT"
REFERENCE_PREFIX = "pspl_"  # the other person sharing the Paystack account uses "ps_": never collides
REFERENCE_RE = re.compile(r"^[a-z0-9_-]{16,50}$")  # Paystack's rule for transfer references
TEST_MODE_OTP = "123456"  # Paystack's documented OTP for test-mode transfers

SUCCESS, FAILED, REVERSED, PENDING = "SUCCESS", "FAILED", "REVERSED", "PENDING"


def payout_reference(transaction_id: uuid.UUID) -> str:
    return f"{REFERENCE_PREFIX}{transaction_id.hex}"


def transaction_id_from_reference(reference: str) -> uuid.UUID | None:
    if not reference.startswith(REFERENCE_PREFIX):
        return None
    try:
        return uuid.UUID(hex=reference[len(REFERENCE_PREFIX):])
    except ValueError:
        return None


def classify(paystack_status: str) -> str:
    s = (paystack_status or "").lower()
    if s == "success":
        return SUCCESS
    if s in ("failed", "rejected", "blocked"):
        return FAILED
    if s == "reversed":
        return REVERSED
    return PENDING  # pending / processing / queued / received / otp / anything unknown: wait, never guess


@dataclass
class Email:
    to: str
    ok: bool
    amount_kobo: int
    recipient: str
    reason: str | None = None


@dataclass
class PayoutResult:
    status: str  # settled | failed | reversed | pending | skipped | duplicate
    emails: list[Email] = field(default_factory=list)
    detail: str | None = None


# ---------------------------------------------------------------- applying an outcome (ledger + records)
def _accounts(db: Session, user_id: uuid.UUID) -> tuple[Account, Account, Account]:
    salary = salary_account(db, user_id)
    if salary is None:
        raise RuntimeError("no salary account")
    return salary, get_or_create_clearing_account(db), get_or_create_system_account(db, AccountType.SYSTEM_FUNDING, PAYOUTS_ACCOUNT_NUMBER)


def _post(db: Session, reference: str, description: str, postings: list[LedgerPosting]) -> bool:
    try:
        post_journal_entry(db, reference=reference, description=description, postings=postings)
        return True
    except DuplicateJournalEntryError:
        return False  # already applied by an earlier delivery


def _refresh_execution(db: Session, txn: Transaction, new_item_status: str, reason: str | None, returned_kobo: int) -> None:
    item = db.scalar(select(SplitExecutionItem).where(SplitExecutionItem.transaction_id == txn.id))
    if item is None:
        return
    item.status = new_item_status
    if reason:
        item.skip_or_fail_reason = reason[:200]
    execution = db.get(SplitExecution, item.execution_id)
    if returned_kobo:  # the money is back in the salary account: the run's totals must say so
        execution.total_beneficiaries_kobo = max(0, execution.total_beneficiaries_kobo - returned_kobo)
        execution.remaining_kobo += returned_kobo
    statuses = [i.status for i in db.scalars(select(SplitExecutionItem).where(SplitExecutionItem.execution_id == execution.id)).all()]
    execution.status = execution_status_from_items(statuses)


def apply_outcome(db: Session, txn: Transaction, outcome: str, reason: str | None = None) -> PayoutResult:
    """Move a payout to its next state exactly once. Caller holds the row lock; this does not commit."""
    current, amount = txn.status, txn.amount_kobo
    ben = db.get(Beneficiary, txn.beneficiary_id) if txn.beneficiary_id else None
    user = db.get(User, txn.user_id)
    recipient = ben.name if ben else txn.destination_label
    salary, clearing, payouts = _accounts(db, txn.user_id)
    emails: list[Email] = []

    if current == "Pending" and outcome == SUCCESS:
        _post(db, f"payout-settle:{txn.id}", "Bank transfer sent", [LedgerPosting(clearing.id, "DEBIT", amount), LedgerPosting(payouts.id, "CREDIT", amount)])
        txn.status, txn.note = "Success", f"Sent to {recipient}"
        _refresh_execution(db, txn, "Success", None, 0)
        title, body, action, result = "Transfer sent", f"NGN {amount // 100:,}.{amount % 100:02d} was sent to {recipient}.", "TRANSFER_SUCCEEDED", "settled"
        emails.append(Email(user.email, True, amount, recipient))
    elif current == "Pending" and outcome in (FAILED, REVERSED):
        _post(db, f"payout-reversal:{txn.id}", "Bank transfer failed: money returned", [LedgerPosting(clearing.id, "DEBIT", amount), LedgerPosting(salary.id, "CREDIT", amount)])
        txn.status = "Reversed" if outcome == REVERSED else "Failed"
        txn.note = (reason or "The bank transfer did not go through")[:300]
        _refresh_execution(db, txn, "Failed", txn.note, amount)
        title, body = "Transfer failed", f"The transfer to {recipient} did not go through. NGN {amount // 100:,}.{amount % 100:02d} is back in your salary account."
        action, result = ("TRANSFER_REVERSED" if outcome == REVERSED else "TRANSFER_FAILED"), "failed"
        emails.append(Email(user.email, False, amount, recipient, txn.note))
    elif current == "Success" and outcome == REVERSED:
        _post(db, f"payout-return:{txn.id}", "Bank returned a sent transfer", [LedgerPosting(payouts.id, "DEBIT", amount), LedgerPosting(salary.id, "CREDIT", amount)])
        txn.status, txn.note = "Reversed", (reason or "Returned by the bank")[:300]
        _refresh_execution(db, txn, "Failed", txn.note, amount)
        title, body = "Transfer returned", f"The transfer to {recipient} was returned by the bank. NGN {amount // 100:,}.{amount % 100:02d} is back in your salary account."
        action, result = "TRANSFER_REVERSED", "reversed"
        emails.append(Email(user.email, False, amount, recipient, txn.note))
    else:
        # Same outcome again, or an out-of-order/late event for a finished payout: finished states never regress.
        return PayoutResult("duplicate")

    db.add(Notification(user_id=txn.user_id, title=title, body=body, link_to="/transactions"))
    record_audit(db, action, txn.user_id, entity_type="TRANSACTION", entity_id=txn.id, metadata_json={"reference": txn.provider_reference, "amountKobo": amount})
    return PayoutResult(result, emails)


# ---------------------------------------------------------------- sending one payout
def _lock(db: Session, transaction_id: uuid.UUID, *, skip_locked: bool = True) -> Transaction | None:
    return db.execute(select(Transaction).where(Transaction.id == transaction_id).with_for_update(skip_locked=skip_locked)).scalar_one_or_none()


_OPERATIONAL_MARKERS = ("balance is not enough", "not enough balance", "insufficient funds in your", "temporarily", "try again later")


def _is_operational_rejection(message: str) -> bool:
    """Refusals caused by OUR float / provider state, not by the user's data: retry later instead of failing."""
    m = (message or "").lower()
    return any(marker in m for marker in _OPERATIONAL_MARKERS)


def process_payout(db: Session, transaction_id: uuid.UUID, provider: TransferProvider) -> PayoutResult:
    """Send (or finish checking) one pending payout. Safe to call any number of times, from any process."""
    settings = get_settings()
    txn = _lock(db, transaction_id)  # SKIP LOCKED: someone else is already on it
    if txn is None or txn.kind != PAYOUT_KIND or txn.status != "Pending":
        db.rollback()
        return PayoutResult("skipped")
    if not settings.transfers_allowed:
        db.rollback()
        return PayoutResult("skipped", detail="transfers are not enabled for this key")
    user = db.get(User, txn.user_id)
    if user is None or user.kyc_status != "APPROVED":
        db.rollback()
        return PayoutResult("skipped", detail="identity verification is not approved")
    ben = db.get(Beneficiary, txn.beneficiary_id) if txn.beneficiary_id else None
    reference = payout_reference(txn.id)
    if ben is None:
        # The beneficiary was deleted. Before failing (and refunding) we MUST ask Paystack whether the money already
        # left, otherwise a transfer that completes later would be paid out AND refunded.
        try:
            transfer = provider.verify_transfer(reference)
        except TransferNotFound:
            result = apply_outcome(db, txn, FAILED, "The beneficiary no longer exists")
            db.commit()
            return result
        except ProviderError as exc:
            db.rollback()  # cannot tell: stay Pending and look again next sweep
            return PayoutResult("pending", detail=str(exc))
        txn.provider_reference = reference
        outcome = classify(transfer.status)
        if outcome == PENDING:
            db.commit()
            return PayoutResult("pending", detail=transfer.status)
        result = apply_outcome(db, txn, outcome, transfer.reason)
        db.commit()
        return result
    if ben.status == "PAUSED":
        db.rollback()
        return PayoutResult("skipped", detail="beneficiary is paused")

    try:
        transfer = _find_or_create_transfer(db, provider, txn, ben, reference)
    except TransferRejected as exc:
        if _is_operational_rejection(str(exc)):
            # Our own Paystack balance is low (or similar): the user did nothing wrong, so do not fail the payout.
            db.rollback()
            return PayoutResult("pending", detail=str(exc))
        result = apply_outcome(db, txn, FAILED, str(exc))
        db.commit()
        return result
    except ProviderError as exc:
        db.rollback()  # uncertain: stay Pending; the reference is deterministic, so the next attempt is safe
        return PayoutResult("pending", detail=str(exc))

    if transfer.status == "otp" and transfer.transfer_code:
        transfer = _finish_otp(provider, transfer)
    txn.provider_reference = reference
    outcome = classify(transfer.status)
    if outcome == PENDING:
        txn.note = "Transfer in progress" if transfer.status != "otp" else "Awaiting OTP confirmation in Paystack"
        db.commit()
        return PayoutResult("pending", detail=transfer.status)
    result = apply_outcome(db, txn, outcome, transfer.reason)
    db.commit()
    return result


def _find_or_create_transfer(db: Session, provider: TransferProvider, txn: Transaction, ben: Beneficiary, reference: str) -> TransferResult:
    try:
        return provider.verify_transfer(reference)  # already created on an earlier attempt? then never create it again
    except TransferNotFound:
        pass
    if not ben.paystack_recipient_code:
        ben.paystack_recipient_code = provider.create_transfer_recipient(ben.account_name or ben.name, ben.account_number, ben.bank_code)
    try:
        return provider.initiate_transfer(
            recipient_code=ben.paystack_recipient_code, amount_kobo=txn.amount_kobo, reference=reference, reason="PaySplit salary split")
    except TransferRejected as rejected:
        try:
            return provider.verify_transfer(reference)  # a "reference already used" refusal means it DID get created
        except TransferNotFound:
            raise rejected from None  # it really was refused: report the refusal, not the lookup miss


def _finish_otp(provider: TransferProvider, transfer: TransferResult) -> TransferResult:
    """Only in test mode: Paystack documents 123456 as the OTP. In live mode the dashboard setting must disable OTP."""
    if not get_settings().paystack_secret_key.startswith("sk_test_"):
        return transfer
    try:
        return provider.finalize_transfer(transfer.transfer_code or "", TEST_MODE_OTP)
    except (TransferRejected, ProviderError):
        return transfer  # stays pending; reconciliation will look again


# ---------------------------------------------------------------- webhook / reconciliation entry points
def apply_provider_event(db: Session, reference: str, outcome: str, reason: str | None = None) -> PayoutResult:
    """A transfer.* webhook, or a verified status found by reconciliation, for one of OUR payouts."""
    txn_id = transaction_id_from_reference(reference)
    txn = None
    # Wait for the lock (do NOT skip): if a payout is mid-send, the webhook must be applied after it, not dropped.
    if txn_id is not None:
        txn = _lock(db, txn_id, skip_locked=False)
    if txn is None:
        txn = db.execute(select(Transaction).where(Transaction.provider_reference == reference, Transaction.kind == PAYOUT_KIND).with_for_update()).scalar_one_or_none()
    if txn is None or txn.kind != PAYOUT_KIND:
        db.rollback()
        return PayoutResult("skipped", detail="not one of our transfers")
    if not txn.provider_reference:
        txn.provider_reference = reference
    result = apply_outcome(db, txn, outcome, reason)
    db.commit()
    return result


def pending_payout_ids(db: Session, *, user_id: uuid.UUID | None = None, older_than: timedelta | None = None, limit: int = 200) -> list[uuid.UUID]:
    stmt = select(Transaction.id).where(Transaction.kind == PAYOUT_KIND, Transaction.status == "Pending")
    if user_id is not None:
        stmt = stmt.where(Transaction.user_id == user_id)
    if older_than is not None:
        stmt = stmt.where(Transaction.created_at <= datetime.now(timezone.utc) - older_than)
    return list(db.scalars(stmt.order_by(Transaction.created_at.asc()).limit(limit)).all())


def process_pending_payouts(session_factory: sessionmaker, provider: TransferProvider, *, user_id: uuid.UUID | None = None,
                            older_than: timedelta | None = None, stop=None) -> tuple[int, list[Email]]:
    """Each payout in its own transaction, so one failure never blocks the rest."""
    with session_factory() as db:
        ids = pending_payout_ids(db, user_id=user_id, older_than=older_than)
    done, emails = 0, []
    for txn_id in ids:
        if stop is not None and stop.is_set():
            break
        with session_factory() as db:
            try:
                result = process_payout(db, txn_id, provider)
            except Exception:  # noqa: BLE001 - leave it Pending; the next sweep tries again
                db.rollback()
                continue
        if result.status in ("settled", "failed", "reversed"):
            done += 1
            emails.extend(result.emails)
    return done, emails


async def send_transfer_emails(emails: list[Email]) -> None:
    from app.providers.email import email_provider

    for e in emails:
        try:
            await email_provider.send_transfer_result_email(e.to, e.ok, e.amount_kobo, e.recipient, e.reason)
        except Exception:  # noqa: BLE001 - best effort; the ledger is already right
            pass


async def dispatch_payouts_in_background(bind, user_id: uuid.UUID) -> None:
    """Right after a split: send this user's new payouts, after the HTTP response has gone out."""
    from fastapi.concurrency import run_in_threadpool

    from app.providers.paystack import get_transfer_provider

    factory = sessionmaker(bind=bind)
    _, emails = await run_in_threadpool(process_pending_payouts, factory, get_transfer_provider(), user_id=user_id)
    await send_transfer_emails(emails)
