from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Literal

EntryType = Literal["DEBIT", "CREDIT"]


@dataclass(frozen=True)
class LedgerPosting:
    account_id: uuid.UUID
    entry_type: EntryType
    amount_kobo: int

    def __post_init__(self) -> None:
        if not isinstance(self.amount_kobo, int) or isinstance(self.amount_kobo, bool) or self.amount_kobo <= 0:
            raise ValueError("amount_kobo must be a positive integer")


class LedgerImbalanceError(Exception):
    """Raised when debits and credits do not balance."""


class DuplicateJournalEntryError(Exception):
    """Raised when a journal entry reference has already been processed."""


def validate_balanced_postings(postings: list[LedgerPosting]) -> None:
    debit_total = sum(p.amount_kobo for p in postings if p.entry_type == "DEBIT")
    credit_total = sum(p.amount_kobo for p in postings if p.entry_type == "CREDIT")
    if debit_total <= 0 or debit_total != credit_total:
        raise LedgerImbalanceError(
            f"Unbalanced journal entry: debits={debit_total} kobo, credits={credit_total} kobo"
        )


def credit_inflow_to_ledger(
    *,
    db_session,
    reference: str,
    clearing_account_id: uuid.UUID,
    destination_account_id: uuid.UUID,
    amount_kobo: int,
    description: str,
    journal_entry_model,
    ledger_line_model,
) -> dict:
    """
    Atomically credit an incoming payment in kobo using double-entry bookkeeping.
    Returns status='duplicate' if the journal entry reference already exists.
    """
    existing = (
        db_session.query(journal_entry_model)
        .filter(journal_entry_model.reference == reference)
        .first()
    )
    if existing is not None:
        return {"status": "duplicate", "journal_entry_id": existing.id}

    postings = [
        LedgerPosting(account_id=clearing_account_id, entry_type="DEBIT", amount_kobo=amount_kobo),
        LedgerPosting(account_id=destination_account_id, entry_type="CREDIT", amount_kobo=amount_kobo),
    ]
    validate_balanced_postings(postings)

    entry = journal_entry_model(
        reference=reference,
        description=description,
    )
    db_session.add(entry)
    db_session.flush()  # populates entry.id before creating lines

    for posting in postings:
        line = ledger_line_model(
            journal_entry_id=entry.id,
            account_id=posting.account_id,
            entry_type=posting.entry_type,
            amount_kobo=posting.amount_kobo,
        )
        db_session.add(line)

    db_session.commit()
    db_session.refresh(entry)

    return {
        "status": "posted",
        "journal_entry_id": entry.id,
        "amount_kobo": amount_kobo,
    }


def get_account_totals_kobo(db_session, account_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[int, int]]:
    """Return {account_id: (credits_kobo, debits_kobo)} summed in the database."""
    from sqlalchemy import func, select

    from app.models.ledger import LedgerLine, LineEntryType

    totals = {account_id: (0, 0) for account_id in account_ids}
    if not account_ids:
        return totals
    rows = db_session.execute(
        select(LedgerLine.account_id, LedgerLine.entry_type, func.coalesce(func.sum(LedgerLine.amount_kobo), 0))
        .where(LedgerLine.account_id.in_(account_ids))
        .group_by(LedgerLine.account_id, LedgerLine.entry_type)
    ).all()
    credits: dict[uuid.UUID, int] = {}
    debits: dict[uuid.UUID, int] = {}
    for account_id, entry_type, total in rows:
        (credits if entry_type == LineEntryType.CREDIT else debits)[account_id] = int(total)
    for account_id in account_ids:
        totals[account_id] = (credits.get(account_id, 0), debits.get(account_id, 0))
    return totals


def get_account_balance_kobo(db_session, account_id: uuid.UUID) -> int:
    credits, debits = get_account_totals_kobo(db_session, [account_id])[account_id]
    return credits - debits


def post_journal_entry(
    db_session,
    *,
    reference: str,
    description: str,
    postings: list[LedgerPosting],
):
    """
    Add a balanced journal entry and its lines to the session WITHOUT committing,
    so callers can commit it atomically with related rows (e.g. a Transaction).
    Raises DuplicateJournalEntryError if the reference already exists.
    """
    from app.models.ledger import JournalEntry, LedgerLine

    validate_balanced_postings(postings)
    exists = db_session.query(JournalEntry.id).filter(JournalEntry.reference == reference).first()
    if exists is not None:
        raise DuplicateJournalEntryError(reference)

    entry = JournalEntry(reference=reference, description=description)
    db_session.add(entry)
    db_session.flush()
    for posting in postings:
        db_session.add(
            LedgerLine(
                journal_entry_id=entry.id,
                account_id=posting.account_id,
                entry_type=posting.entry_type,
                amount_kobo=posting.amount_kobo,
            )
        )
    db_session.flush()
    return entry
