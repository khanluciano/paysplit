"""Reconcile our books against themselves and against Paystack (scope §5 'Reconciliation').

Read-only: it reports mismatches for a human to act on, it never changes money.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.models.ledger import Account, AccountType, JournalEntry, LedgerLine, LineEntryType
from app.models.payment import Transaction
from app.providers.paystack import TransferNotFound, TransferProvider
from app.services import transfer_service

PAYOUT_KIND = transfer_service.PAYOUT_KIND
STUCK_AFTER = timedelta(hours=1)


@dataclass
class Finding:
    kind: str
    severity: str  # "error" | "warning"
    message: str
    reference: str | None = None


@dataclass
class Report:
    checkedAt: str
    journalEntriesChecked: int = 0
    payoutsChecked: int = 0
    providerChecked: int = 0
    providerAvailable: bool = True
    findings: list[Finding] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(f.severity == "error" for f in self.findings)


def run_reconciliation(db: Session, provider: TransferProvider | None, *, provider_limit: int = 25) -> Report:
    now = datetime.now(timezone.utc)
    report = Report(checkedAt=now.isoformat())

    # 1. Every journal entry balances: debits == credits (the double-entry invariant).
    debit = func.coalesce(func.sum(case((LedgerLine.entry_type == LineEntryType.DEBIT, LedgerLine.amount_kobo), else_=0)), 0)
    credit = func.coalesce(func.sum(case((LedgerLine.entry_type == LineEntryType.CREDIT, LedgerLine.amount_kobo), else_=0)), 0)
    report.journalEntriesChecked = db.scalar(select(func.count()).select_from(JournalEntry)) or 0
    for ref, d, c in db.execute(
        select(JournalEntry.reference, debit, credit)
        .join(LedgerLine, LedgerLine.journal_entry_id == JournalEntry.id)
        .group_by(JournalEntry.id, JournalEntry.reference)
        .having(debit != credit)
    ):
        report.findings.append(Finding("unbalanced_entry", "error", f"Debits {d} != credits {c} (kobo)", ref))

    # 2. A user's salary account can never be negative.
    for acct in db.scalars(select(Account).where(Account.account_type == AccountType.SALARY)):
        bal = acct.derived_balance_kobo
        if bal < 0:
            report.findings.append(Finding("negative_balance", "error", f"Salary account balance is {bal} kobo", acct.account_number))

    # 3. Successful money-in/out records must have a ledger entry behind them.
    for ref in db.scalars(
        select(Transaction.reference).where(Transaction.status == "Success", Transaction.journal_entry_id.is_(None),
                                            Transaction.kind.in_(("SALARY_INFLOW", PAYOUT_KIND)))
    ):
        report.findings.append(Finding("missing_ledger_entry", "error", "Successful transaction has no journal entry", ref))

    # 4. Payouts: stuck pending, and our status vs Paystack's own record.
    payouts = db.scalars(
        select(Transaction).where(Transaction.kind == PAYOUT_KIND, Transaction.status.in_(("Pending", "Success", "Failed", "Reversed")),
                                  Transaction.provider_reference.is_not(None)).order_by(Transaction.created_at.desc()).limit(provider_limit * 4)
    ).all()
    report.payoutsChecked = len(payouts)
    for t in payouts:
        created = t.created_at if t.created_at.tzinfo else t.created_at.replace(tzinfo=timezone.utc)
        if t.status == "Pending" and now - created > STUCK_AFTER:
            report.findings.append(Finding("stuck_pending", "warning", "Payout pending for over an hour", t.provider_reference))
    if provider is not None:
        for t in payouts[:provider_limit]:
            try:
                remote = transfer_service.classify(provider.verify_transfer(t.provider_reference).status)
            except TransferNotFound:
                report.providerChecked += 1
                report.findings.append(Finding("unknown_at_provider", "error", "Paystack has no transfer with this reference", t.provider_reference))
                continue
            except Exception:  # noqa: BLE001 - provider down or quota hit: say so, do not guess
                report.providerAvailable = False
                break
            report.providerChecked += 1
            local = t.status
            if remote == transfer_service.PENDING:
                continue
            if local in ("Failed", "Reversed") and remote == transfer_service.SUCCESS:
                # We refunded the user but the bank money DID go out: the one dangerous mismatch (double payment).
                report.findings.append(Finding("paid_but_refunded", "error", f"We say {local} and refunded the user; Paystack says success", t.provider_reference))
            elif (local == "Pending") or (local == "Success" and remote in (transfer_service.FAILED, transfer_service.REVERSED)):
                report.findings.append(Finding("status_mismatch", "error", f"We say {local}; Paystack says {remote.lower()}", t.provider_reference))
            elif local == "Success" and remote != transfer_service.SUCCESS:
                report.findings.append(Finding("status_mismatch", "warning", f"We say {local}; Paystack says {remote.lower()}", t.provider_reference))
    return report
