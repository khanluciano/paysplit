from __future__ import annotations

import uuid
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models.payment import Beneficiary, Transaction, Wallet
from app.models.rule import SplitExecution, SplitExecutionItem, SplitRule


def transaction_to_dict(t: Transaction) -> dict:
    """Shape the frontend's LedgerTransaction expects."""
    return {
        "id": str(t.id),
        "reference": t.reference,
        "destinationLabel": t.destination_label,
        "category": t.category,
        "kind": t.kind,
        "walletId": str(t.wallet_id) if t.wallet_id else None,
        "beneficiaryId": str(t.beneficiary_id) if t.beneficiary_id else None,
        "ruleId": str(t.rule_id) if t.rule_id else None,
        "dateIso": t.created_at.isoformat(),
        "status": t.status,
        "amountKobo": t.amount_kobo,
        "signedDisplayKobo": t.signed_display_kobo,
        "note": t.note,
        "providerReference": t.provider_reference,
        "feeKobo": t.fee_kobo,
    }


def list_recent_transactions(db: Session, user_id: uuid.UUID, limit: int = 50) -> list[dict]:
    rows = db.scalars(
        select(Transaction).where(Transaction.user_id == user_id).order_by(Transaction.created_at.desc(), Transaction.id).limit(limit)
    ).all()
    return [transaction_to_dict(t) for t in rows]


# ---------------------------------------------------------------- Story 12: filtered, paginated history
LAGOS = timezone(timedelta(hours=1))  # West Africa Time (no daylight saving)
KINDS = {"SALARY_INFLOW", "WALLET_SPLIT", "BENEFICIARY_PAYOUT", "WALLET_TO_SALARY"}
STATUSES = {"Success", "Pending", "Failed", "Skipped", "Retrying", "Reversed"}


def escape_like(text: str) -> str:
    """Make user text match literally: % and _ are LIKE wildcards, \\ is the escape character."""
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def day_start_utc(d: date) -> datetime:
    return datetime.combine(d, time.min, tzinfo=LAGOS).astimezone(timezone.utc)


def query_transactions(
    db: Session,
    user_id: uuid.UUID,
    *,
    kinds: set[str] | None = None,
    status: str | None = None,
    wallet_id: uuid.UUID | None = None,
    beneficiary_id: uuid.UUID | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    q: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> tuple[list[Transaction], int]:
    conditions = [Transaction.user_id == user_id]  # every query is scoped to the caller
    if kinds:
        conditions.append(Transaction.kind.in_(kinds))
    if status:
        conditions.append(Transaction.status == status)
    if wallet_id:
        conditions.append(Transaction.wallet_id == wallet_id)
    if beneficiary_id:
        conditions.append(Transaction.beneficiary_id == beneficiary_id)
    if date_from:
        conditions.append(Transaction.created_at >= day_start_utc(date_from))
    if date_to:
        conditions.append(Transaction.created_at < day_start_utc(date_to + timedelta(days=1)))  # inclusive of that day
    if q and q.strip():
        like = f"%{escape_like(q.strip().lower())}%"
        conditions.append(
            or_(
                func.lower(Transaction.reference).like(like, escape="\\"),
                func.lower(Transaction.destination_label).like(like, escape="\\"),
                func.lower(Transaction.category).like(like, escape="\\"),
                func.lower(func.coalesce(Transaction.provider_reference, "")).like(like, escape="\\"),
            )
        )
    total = db.scalar(select(func.count()).select_from(Transaction).where(*conditions)) or 0
    rows = db.scalars(
        select(Transaction).where(*conditions)
        .order_by(Transaction.created_at.desc(), Transaction.id.desc())
        .limit(page_size).offset((page - 1) * page_size)
    ).all()
    return list(rows), total


def transaction_detail(db: Session, t: Transaction) -> dict:
    """The list item plus who paid whom, the rule/run it came from, and why it failed (FR-23)."""
    wallet = db.get(Wallet, t.wallet_id) if t.wallet_id else None
    beneficiary = db.get(Beneficiary, t.beneficiary_id) if t.beneficiary_id else None
    rule = db.get(SplitRule, t.rule_id) if t.rule_id else None
    item = db.scalar(select(SplitExecutionItem).where(SplitExecutionItem.transaction_id == t.id))
    execution = db.get(SplitExecution, item.execution_id) if item else None

    wallet_name = wallet.name if wallet else t.destination_label
    if t.kind == "SALARY_INFLOW":
        source = "Sandbox simulation" if (t.reference or "").startswith("sim:") else "Employer / bank transfer"
        destination = "Salary Account"
    elif t.kind == "WALLET_TO_SALARY":
        source, destination = f"Wallet: {wallet_name}", "Salary Account"
    elif t.kind == "WALLET_SPLIT":
        source, destination = "Salary Account", f"Wallet: {wallet_name}"
    else:
        label = beneficiary.name if beneficiary else t.destination_label
        tail = f" (••••{beneficiary.account_number[-4:]})" if beneficiary else ""
        source, destination = "Salary Account", f"{label}{tail}"

    reason = None
    if t.status in ("Failed", "Skipped", "Reversed"):
        reason = (item.skip_or_fail_reason if item and item.skip_or_fail_reason else None) or t.note or None
    data = transaction_to_dict(t)
    data.update(
        source=source,
        destination=destination,
        ruleName=rule.name if rule else (item.rule_name_snapshot if item else None),
        executionId=str(execution.id) if execution else None,
        executionStatus=execution.status if execution else None,
        failureReason=reason,
        receiptAvailable=t.status == "Success",
    )
    return data
