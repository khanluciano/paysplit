import hashlib
import hmac
import json
import uuid
import pytest

from app.services.ledger_service import (
    LedgerImbalanceError,
    LedgerPosting,
    credit_inflow_to_ledger,
    validate_balanced_postings,
)
from app.services.webhook_security import verify_paystack_signature


def test_valid_paystack_signature():
    secret = "sk_test_12345"
    payload = json.dumps({"event": "charge.success", "data": {"reference": "ref_001", "amount": 500000}}).encode()
    sig = hmac.new(secret.encode(), payload, hashlib.sha512).hexdigest()
    assert verify_paystack_signature(payload, sig, secret) is True


def test_invalid_paystack_signature_rejected():
    assert verify_paystack_signature(b'{"event":"charge.success"}', "bad_sig", "sk_test_12345") is False


def test_balanced_postings_passes():
    acc1 = uuid.uuid4()
    acc2 = uuid.uuid4()
    validate_balanced_postings([
        LedgerPosting(account_id=acc1, entry_type="DEBIT", amount_kobo=15000000),
        LedgerPosting(account_id=acc2, entry_type="CREDIT", amount_kobo=15000000),
    ])


def test_unbalanced_postings_raises():
    acc1 = uuid.uuid4()
    acc2 = uuid.uuid4()
    with pytest.raises(LedgerImbalanceError):
        validate_balanced_postings([
            LedgerPosting(account_id=acc1, entry_type="DEBIT", amount_kobo=15000000),
            LedgerPosting(account_id=acc2, entry_type="CREDIT", amount_kobo=10000000),
        ])


def test_idempotent_credit_prevents_double_posting():
    class FakeEntry:
        reference = None

        def __init__(self, reference: str, description: str):
            self.id = uuid.uuid4()
            self.reference = reference
            self.description = description

    class FakeLine:
        def __init__(self, journal_entry_id: uuid.UUID, account_id: uuid.UUID, entry_type: str, amount_kobo: int):
            self.id = uuid.uuid4()
            self.journal_entry_id = journal_entry_id
            self.account_id = account_id
            self.entry_type = entry_type
            self.amount_kobo = amount_kobo

    entries: list[FakeEntry] = []

    class FakeQuery:
        def __init__(self, model):
            self.model = model
            self._key = None

        def filter(self, _expr):
            return self

        def first(self):
            for e in entries:
                if e.reference == self._key:
                    return e
            return None

    class FakeDB:
        def query(self, model):
            q = FakeQuery(model)
            q._key = "paystack:charge.success:ref_abc"
            return q

        def add(self, obj):
            if isinstance(obj, FakeEntry):
                entries.append(obj)

        def flush(self):
            pass

        def commit(self):
            pass

        def refresh(self, obj):
            pass

    db = FakeDB()
    clearing_id = uuid.uuid4()
    dest_id = uuid.uuid4()
    first = credit_inflow_to_ledger(
        db_session=db,
        reference="paystack:charge.success:ref_abc",
        clearing_account_id=clearing_id,
        destination_account_id=dest_id,
        amount_kobo=25000000,
        description="Salary inflow ref_abc",
        journal_entry_model=FakeEntry,
        ledger_line_model=FakeLine,
    )
    second = credit_inflow_to_ledger(
        db_session=db,
        reference="paystack:charge.success:ref_abc",
        clearing_account_id=clearing_id,
        destination_account_id=dest_id,
        amount_kobo=25000000,
        description="Salary inflow ref_abc",
        journal_entry_model=FakeEntry,
        ledger_line_model=FakeLine,
    )

    assert first["status"] == "posted"
    assert second["status"] == "duplicate"
    assert len(entries) == 1
