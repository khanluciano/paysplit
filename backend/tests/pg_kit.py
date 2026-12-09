"""Test-data builders and fakes shared by the Postgres integration tests."""
from __future__ import annotations

import hashlib
import hmac
import json
import threading
import uuid
from types import SimpleNamespace

from sqlalchemy import func, select

from app.core.security import hash_password
from app.models.ledger import Account, AccountType, JournalEntry, LedgerLine, LineEntryType
from app.models.payment import Beneficiary, Transaction, Wallet
from app.models.rule import SplitRule
from app.models.user import User
from app.providers.paystack import (
    DedicatedAccount,
    ProviderError,
    TransferNotFound,
    TransferRejected,
    TransferResult,
    VerifiedTransaction,
)
from app.services import split_service
from app.services.ledger_service import get_account_balance_kobo
from app.services.salary_service import record_salary_inflow

PAYSTACK_SECRET = "sk_test_pg_integration_secret"
DIDIT_SECRET = "didit_pg_integration_secret"
PASSWORD = "correct-horse-battery-staple"


class Kit:
    def __init__(self, Session):
        self.Session = Session

    # ---- people and destinations
    def user(self, email="a@example.com", kyc="APPROVED", **fields) -> uuid.UUID:
        with self.Session() as db:
            u = User(full_name=fields.pop("full_name", "Ada Obi"), email=email, password_hash=hash_password(PASSWORD),
                     is_email_verified=True, kyc_status=kyc, phone=fields.pop("phone", "08031234567"), **fields)
            db.add(u)
            db.flush()
            db.add(Account(user_id=u.id, account_type=AccountType.SALARY, account_number="PS" + uuid.uuid4().hex[:18]))
            db.commit()
            return u.id

    def wallet(self, uid, name="Rent") -> uuid.UUID:
        with self.Session() as db:
            acc = Account(user_id=uid, account_type=AccountType.SAVINGS_WALLET, account_number="PS" + uuid.uuid4().hex[:18])
            db.add(acc)
            db.flush()
            w = Wallet(user_id=uid, account_id=acc.id, name=name, category="Savings")
            db.add(w)
            db.commit()
            return w.id

    def beneficiary(self, uid, name="Mum", status="ACTIVE") -> uuid.UUID:
        with self.Session() as db:
            b = Beneficiary(user_id=uid, name=name, category="Family", bank_name="Test Bank", bank_code="001",
                            account_number=str(uuid.uuid4().int)[:10], account_name=name.upper(), status=status)
            db.add(b)
            db.commit()
            return b.id

    def rule(self, uid, *, wallet=None, beneficiary=None, value=100, priority=1, kind="FIXED_KOBO", status="ACTIVE", name=None) -> uuid.UUID:
        with self.Session() as db:
            r = SplitRule(user_id=uid, name=name or f"rule-{uuid.uuid4().hex[:4]}", priority=priority, rule_type=kind, value=value,
                          destination_type="WALLET" if wallet else "BENEFICIARY", target_wallet_id=wallet, beneficiary_id=beneficiary, status=status)
            db.add(r)
            db.commit()
            return r.id

    # ---- money
    def pay(self, uid, amount, ref=None) -> uuid.UUID:
        with self.Session() as db:
            return record_salary_inflow(db, user=db.get(User, uid), amount_kobo=amount,
                                        ledger_reference=ref or f"paystack:charge.success:{uuid.uuid4()}", source="PAYSTACK").transaction_id

    def run(self, uid, ref=None):
        with self.Session() as db:
            return split_service.run_split(db, db.get(User, uid), trigger="MANUAL", source_reference=ref or f"manual:{uuid.uuid4()}")

    def salary(self, uid) -> int:
        with self.Session() as db:
            return get_account_balance_kobo(db, split_service.salary_account(db, uid).id)

    def balance_of(self, account_number) -> int:
        with self.Session() as db:
            acc = db.scalar(select(Account).where(Account.account_number == account_number))
            return get_account_balance_kobo(db, acc.id) if acc else 0

    def wallet_balance(self, wallet_id) -> int:
        with self.Session() as db:
            return get_account_balance_kobo(db, db.get(Wallet, wallet_id).account_id)

    def totals(self) -> tuple[int, int]:
        with self.Session() as db:
            d = db.scalar(select(func.coalesce(func.sum(LedgerLine.amount_kobo), 0)).where(LedgerLine.entry_type == LineEntryType.DEBIT))
            c = db.scalar(select(func.coalesce(func.sum(LedgerLine.amount_kobo), 0)).where(LedgerLine.entry_type == LineEntryType.CREDIT))
            return int(d), int(c)

    def count(self, model, *where) -> int:
        with self.Session() as db:
            return db.scalar(select(func.count()).select_from(model).where(*where)) or 0


# ---------------------------------------------------------------- fakes for the outside world
class FakeVerifier:
    """Paystack 'verify transaction': confirms whatever amount it was told to expect."""

    def __init__(self):
        self.calls = 0
        self.amounts: dict[str, int] = {}

    def verify_transaction(self, reference):
        self.calls += 1
        return VerifiedTransaction(reference, "success", self.amounts.get(reference, 0), "NGN")


class FakeDva:
    def __init__(self):
        self.customers = self.accounts = 0
        self.lock = threading.Lock()

    def create_customer(self, email, first_name, last_name, phone):
        with self.lock:
            self.customers += 1
            return f"CUS_{self.customers}"

    def create_dedicated_account(self, customer_code, preferred_bank):
        with self.lock:
            self.accounts += 1
            return DedicatedAccount(f"9900000{self.accounts:03d}", "PAYSPLIT/TEST", "Test Bank")


class FakeTransfers:
    def __init__(self):
        self.created: dict[str, dict] = {}
        self.initiated = 0
        self.status = "pending"
        self.lock = threading.Lock()

    def create_transfer_recipient(self, name, account_number, bank_code):
        return "RCP_1"

    def initiate_transfer(self, *, recipient_code, amount_kobo, reference, reason):
        with self.lock:
            if reference in self.created:
                raise TransferRejected("reference already used")
            self.initiated += 1
            self.created[reference] = {"status": self.status, "amount": amount_kobo, "code": f"TRF_{self.initiated}"}
            return TransferResult(reference, self.status, f"TRF_{self.initiated}", amount_kobo)

    def finalize_transfer(self, transfer_code, otp):
        raise TransferRejected("not needed")

    def verify_transfer(self, reference):
        t = self.created.get(reference)
        if t is None:
            raise TransferNotFound(reference)
        return TransferResult(reference, t["status"], t["code"], t["amount"])


class FakeEmail:
    def __init__(self):
        self.verification: list[tuple[str, str]] = []

    async def send_verification_code(self, email, code):
        self.verification.append((email, code))

    async def send_kyc_status_email(self, *a, **k): ...
    async def send_salary_received_email(self, *a, **k): ...
    async def send_split_summary_email(self, *a, **k): ...
    async def send_transfer_result_email(self, *a, **k): ...


def paystack_signature(raw: bytes, secret: str = PAYSTACK_SECRET) -> str:
    return hmac.new(secret.encode(), raw, hashlib.sha512).hexdigest()


def charge_event(reference: str, amount: int, *, customer_code: str, account: str) -> dict:
    return {"event": "charge.success", "data": {
        "reference": reference, "amount": amount, "currency": "NGN", "status": "success", "channel": "dedicated_nuban",
        "customer": {"customer_code": customer_code}, "authorization": {"receiver_bank_account_number": account}}}


def settings_namespace(**over):
    base = dict(jwt_secret_key="pg-integration-secret-" + "x" * 40, jwt_expiry_minutes=30, otp_expiry_minutes=10,
                paystack_secret_key=PAYSTACK_SECRET, didit_webhook_secret=DIDIT_SECRET, app_env="development",
                transfers_allowed=True, dva_preferred_bank="test-bank", frontend_url="http://localhost:5173")
    base.update(over)
    return SimpleNamespace(**base)
