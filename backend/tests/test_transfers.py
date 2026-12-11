from __future__ import annotations

import hashlib
import hmac
import json
import re
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db, get_verified_user
from app.core.database import Base
from app.core.rate_limit import limiter
from app.main import app
from app.models.audit_log import AuditLog
from app.models.ledger import Account, AccountType, LedgerLine, LineEntryType
from app.models.payment import Beneficiary, Transaction, Wallet
from app.models.rule import SplitExecution, SplitExecutionItem, SplitRule
from app.models.user import Notification, User
from app.providers.paystack import ProviderError, TransferNotFound, TransferRejected, TransferResult
from app.services import salary_service, scheduler, split_service, transfer_service
from app.services.ledger_service import get_account_balance_kobo
from app.services.salary_service import record_salary_inflow
from app.services.transfer_service import PAYOUTS_ACCOUNT_NUMBER, REFERENCE_RE, payout_reference, process_payout

SECRET = "sk_test_unit_secret"
KEY = {"test": SimpleNamespace(paystack_secret_key=SECRET, transfers_allowed=True),
       "live_blocked": SimpleNamespace(paystack_secret_key="sk_live_x", transfers_allowed=False),
       "live_allowed": SimpleNamespace(paystack_secret_key="sk_live_x", transfers_allowed=True)}


class FakePaystack:
    """Behaves like Paystack's transfer API, with switches for every awkward real-world case."""

    def __init__(self):
        self.created: dict[str, dict] = {}
        self.recipients = self.initiated = self.verifies = self.finalized = 0
        self.initiate_status = "pending"       # what a fresh transfer reports
        self.initiate_mode = "ok"              # ok | reject | down | created_then_timeout
        self.verify_down = False
        self.reject_reason = "Insufficient balance"

    def create_transfer_recipient(self, name, account_number, bank_code):
        self.recipients += 1
        return f"RCP_{self.recipients}"

    def initiate_transfer(self, *, recipient_code, amount_kobo, reference, reason):
        self.initiated += 1
        assert REFERENCE_RE.match(reference), reference
        if self.initiate_mode == "reject":
            raise TransferRejected(self.reject_reason)
        if self.initiate_mode == "down":
            raise ProviderError("Paystack is temporarily unavailable")
        self.created[reference] = {"status": self.initiate_status, "amount": amount_kobo, "code": f"TRF_{self.initiated}"}
        if self.initiate_mode == "created_then_timeout":
            raise ProviderError("timed out after Paystack created the transfer")
        return self._result(reference)

    def finalize_transfer(self, transfer_code, otp):
        self.finalized += 1
        assert otp == "123456"
        for ref, t in self.created.items():
            if t["code"] == transfer_code:
                t["status"] = "success"
                return self._result(ref)
        raise TransferRejected("unknown transfer")

    def verify_transfer(self, reference):
        self.verifies += 1
        if self.verify_down:
            raise ProviderError("down")
        if reference not in self.created:
            raise TransferNotFound(reference)
        return self._result(reference)

    def _result(self, ref):
        t = self.created[ref]
        return TransferResult(ref, t["status"], t["code"], t["amount"])


class FakeEmail:
    def __init__(self):
        self.sent = []

    async def send_transfer_result_email(self, to, ok, amount_kobo, recipient, reason=None):
        self.sent.append((to, ok, amount_kobo, recipient))

    async def send_split_summary_email(self, *a, **k): ...
    async def send_salary_received_email(self, *a, **k): ...


@pytest.fixture
def env(monkeypatch):
    import app.api.v1.webhooks as webhooks_module
    import app.providers.email as email_module
    import app.providers.paystack as paystack_module

    ps, mail = FakePaystack(), FakeEmail()
    monkeypatch.setattr(transfer_service, "get_settings", lambda: KEY["test"])
    monkeypatch.setattr(webhooks_module, "get_settings", lambda: SimpleNamespace(paystack_secret_key=SECRET, didit_webhook_secret="x"))
    monkeypatch.setattr(email_module, "email_provider", mail)
    monkeypatch.setattr(split_service, "email_provider", mail)
    monkeypatch.setattr(salary_service, "email_provider", mail)
    monkeypatch.setattr(paystack_module, "get_transfer_provider", lambda: ps)
    engine = create_engine("sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    current = {"id": None}

    class H:
        pass

    h = H()
    h.Session, h.ps, h.mail, h.current = Session, ps, mail, current

    def make_user(email="a@example.com", kyc="APPROVED"):
        with Session() as db:
            u = User(full_name="Ada Obi", email=email, password_hash="x", is_email_verified=True, kyc_status=kyc)
            db.add(u)
            db.flush()
            db.add(Account(user_id=u.id, account_type=AccountType.SALARY, account_number="PS" + uuid.uuid4().hex[:18]))
            db.commit()
            return u.id

    def setup_payout(uid, *, amount=2_000_000, salary=10_000_000, with_wallet=False, ben_status="ACTIVE"):
        """One salary, one beneficiary rule (and optionally a wallet rule) -> returns the PENDING payout transaction id."""
        with Session() as db:
            b = Beneficiary(user_id=uid, name="Mum", category="Family", bank_name="Test Bank", bank_code="001",
                            account_number="0000000000", account_name="MUM TEST", status=ben_status)
            db.add(b)
            db.flush()
            db.add(SplitRule(user_id=uid, name="Mum", priority=2, rule_type="FIXED_KOBO", value=amount, destination_type="BENEFICIARY",
                             beneficiary_id=b.id, status="ACTIVE"))
            if with_wallet:
                acc = Account(user_id=uid, account_type=AccountType.SAVINGS_WALLET, account_number="PS" + uuid.uuid4().hex[:18])
                db.add(acc)
                db.flush()
                w = Wallet(user_id=uid, account_id=acc.id, name="Rent", category="Savings")
                db.add(w)
                db.flush()
                db.add(SplitRule(user_id=uid, name="Rent", priority=1, rule_type="FIXED_KOBO", value=1_000_000, destination_type="WALLET",
                                 target_wallet_id=w.id, status="ACTIVE"))
            db.commit()
            record_salary_inflow(db, user=db.get(User, uid), amount_kobo=salary, ledger_reference=f"paystack:charge.success:{uuid.uuid4()}", source="PAYSTACK")
            assert split_service.run_split(db, db.get(User, uid), trigger="MANUAL", source_reference=f"manual:{uuid.uuid4()}").status == "executed"
            return db.scalar(select(Transaction.id).where(Transaction.kind == "BENEFICIARY_PAYOUT", Transaction.user_id == uid))

    def process(txn_id):
        with Session() as db:
            return process_payout(db, txn_id, ps)

    def state(txn_id):
        with Session() as db:
            t = db.get(Transaction, txn_id)
            ex = db.scalar(select(SplitExecution).where(SplitExecution.user_id == t.user_id))
            return SimpleNamespace(status=t.status, note=t.note, ref=t.provider_reference, ex_status=ex.status, ex_remaining=ex.remaining_kobo, ex_bens=ex.total_beneficiaries_kobo,
                                   item=db.scalar(select(SplitExecutionItem.status).where(SplitExecutionItem.transaction_id == txn_id)))

    def balance(account_number=None, *, uid=None, kind=None):
        with Session() as db:
            if uid:
                acc = split_service.salary_account(db, uid)
            else:
                acc = db.scalar(select(Account).where(Account.account_number == account_number))
            return get_account_balance_kobo(db, acc.id) if acc else 0

    def override_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    def override_user():
        with Session() as db:
            u = db.get(User, current["id"])
            db.expunge(u)
            return u

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_verified_user] = override_user
    limiter.reset()
    h.make_user, h.setup_payout, h.process, h.state, h.balance = make_user, setup_payout, process, state, balance
    h.clearing = lambda: balance(transfer_service.CLEARING_ACCOUNT_NUMBER if hasattr(transfer_service, "CLEARING_ACCOUNT_NUMBER") else salary_service.CLEARING_ACCOUNT_NUMBER)
    h.payouts = lambda: balance(PAYOUTS_ACCOUNT_NUMBER)
    with TestClient(app) as client:
        h.client = client
        yield h
    app.dependency_overrides.pop(get_db, None)
    app.dependency_overrides.pop(get_verified_user, None)
    Base.metadata.drop_all(engine)
    engine.dispose()


def webhook(env, event, reference, secret=SECRET, **data):
    body = {"event": event, "data": {"reference": reference, **data}}
    raw = json.dumps(body).encode()
    sig = hmac.new(secret.encode(), raw, hashlib.sha512).hexdigest()
    return env.client.post("/api/v1/webhooks/paystack", content=raw, headers={"x-paystack-signature": sig, "content-type": "application/json"})


def ledger_is_balanced(env):
    with env.Session() as db:
        d = db.scalar(select(func.coalesce(func.sum(LedgerLine.amount_kobo), 0)).where(LedgerLine.entry_type == LineEntryType.DEBIT))
        c = db.scalar(select(func.coalesce(func.sum(LedgerLine.amount_kobo), 0)).where(LedgerLine.entry_type == LineEntryType.CREDIT))
    return d == c


# ====================================================================== references
def test_reference_is_deterministic_valid_for_paystack_and_distinct_from_the_other_integrators_prefix():
    tid = uuid.uuid4()
    ref = payout_reference(tid)
    assert ref == payout_reference(tid) and REFERENCE_RE.match(ref) and 16 <= len(ref) <= 50
    assert ref.startswith("pspl_") and not ref.startswith("ps_") and transfer_service.transaction_id_from_reference(ref) == tid
    assert transfer_service.transaction_id_from_reference("ps_d1ade5481ead405787556f7d804c1e12_2") is None
    assert transfer_service.transaction_id_from_reference("pspl_not-hex") is None


# ====================================================================== the happy path
def test_payout_is_sent_once_stays_pending_then_the_success_webhook_settles_it(env):
    uid = env.make_user()
    tid = env.setup_payout(uid)
    assert env.clearing() == 2_000_000                                   # held, as in Story 10
    res = env.process(tid)
    assert res.status == "pending" and env.ps.initiated == 1 and env.ps.recipients == 1
    s = env.state(tid)
    assert s.status == "Pending" and s.ref == payout_reference(tid) and s.ex_status == "Pending"
    assert env.process(tid).status == "pending" and env.ps.initiated == 1  # a second pass finds the existing transfer, sends nothing

    out = webhook(env, "transfer.success", payout_reference(tid))
    assert out.status_code == 200 and out.json()["status"] == "processed"
    s = env.state(tid)
    assert (s.status, s.item, s.ex_status) == ("Success", "Success", "Successful")
    assert env.clearing() == 0 and env.payouts() == 2_000_000          # left the platform: clearing is empty again
    assert env.balance(uid=uid) == 10_000_000 - 2_000_000                # the salary account was debited once, at the split
    assert env.mail.sent == [("a@example.com", True, 2_000_000, "Mum")]
    with env.Session() as db:
        assert db.scalar(select(Notification.id).where(Notification.title == "Transfer sent")) is not None
        assert db.scalar(select(AuditLog.id).where(AuditLog.action == "TRANSFER_SUCCEEDED")) is not None
    assert ledger_is_balanced(env)


def test_a_transfer_that_succeeds_immediately_settles_without_waiting(env):
    uid = env.make_user()
    tid = env.setup_payout(uid)
    env.ps.initiate_status = "success"
    assert env.process(tid).status == "settled"
    assert env.state(tid).status == "Success" and env.clearing() == 0 and env.payouts() == 2_000_000


def test_recipient_is_created_once_and_reused(env):
    uid = env.make_user()
    tid = env.setup_payout(uid)
    env.process(tid)
    with env.Session() as db:
        assert db.scalar(select(Beneficiary.paystack_recipient_code)) == "RCP_1"
    assert env.ps.recipients == 1


# ====================================================================== failures return the money
def test_our_own_low_paystack_balance_keeps_the_payout_pending(env):
    uid = env.make_user()
    tid = env.setup_payout(uid)
    env.ps.initiate_mode = "reject"
    env.ps.reject_reason = "Your balance is not enough to fulfil this request"
    res = env.process(tid)
    assert res.status == "pending" and env.state(tid).status == "Pending"   # not the user's fault: retry later, never refund
    env.ps.initiate_mode = "ok"
    assert env.process(tid).status in ("pending", "settled")


def test_a_refused_transfer_returns_the_money_and_updates_the_run(env):
    uid = env.make_user()
    tid = env.setup_payout(uid, with_wallet=True)                        # a wallet rule succeeded, the payout will not
    env.ps.initiate_mode = "reject"
    res = env.process(tid)
    assert res.status == "failed"
    s = env.state(tid)
    assert (s.status, s.item, s.ex_status) == ("Failed", "Failed", "Partially Completed")
    assert "Insufficient balance" in s.note
    assert env.clearing() == 0 and env.balance(uid=uid) == 10_000_000 - 1_000_000      # only the wallet allocation stays out
    assert (s.ex_bens, s.ex_remaining) == (0, 9_000_000)               # the run's own totals tell the truth
    assert env.mail.sent == [] and res.emails[0].ok is False
    with env.Session() as db:
        assert db.scalar(select(Notification.body).where(Notification.title == "Transfer failed")).endswith("is back in your salary account.")
    assert ledger_is_balanced(env)


def test_failed_webhook_after_pending_returns_the_money_and_a_beneficiary_only_run_becomes_failed(env):
    uid = env.make_user()
    tid = env.setup_payout(uid)
    env.process(tid)
    assert webhook(env, "transfer.failed", payout_reference(tid), reason="Account closed").json()["status"] == "processed"
    s = env.state(tid)
    assert (s.status, s.ex_status) == ("Failed", "Failed") and "Account closed" in s.note
    assert env.balance(uid=uid) == 10_000_000 and env.clearing() == 0


def test_reversed_webhook_after_a_successful_transfer_returns_the_money(env):
    uid = env.make_user()
    tid = env.setup_payout(uid)
    env.ps.initiate_status = "success"
    env.process(tid)
    assert env.payouts() == 2_000_000
    assert webhook(env, "transfer.reversed", payout_reference(tid)).json()["status"] == "processed"
    assert env.state(tid).status == "Reversed" and env.payouts() == 0 and env.balance(uid=uid) == 10_000_000
    assert ledger_is_balanced(env)


def test_reversed_while_still_pending_is_a_reversal_too(env):
    uid = env.make_user()
    tid = env.setup_payout(uid)
    env.process(tid)
    webhook(env, "transfer.reversed", payout_reference(tid))
    assert env.state(tid).status == "Reversed" and env.balance(uid=uid) == 10_000_000 and env.clearing() == 0


# ====================================================================== idempotency and ordering
def test_duplicate_and_out_of_order_events_never_move_money_twice(env):
    uid = env.make_user()
    tid = env.setup_payout(uid)
    env.process(tid)
    ref = payout_reference(tid)
    assert webhook(env, "transfer.success", ref).json()["status"] == "processed"
    snapshot = (env.clearing(), env.payouts(), env.balance(uid=uid))
    for event in ("transfer.success", "transfer.success", "transfer.failed"):   # redelivery, and a contradictory late 'failed'
        assert webhook(env, event, ref).json()["status"] == "duplicate"
    assert (env.clearing(), env.payouts(), env.balance(uid=uid)) == snapshot and env.state(tid).status == "Success"
    # and the other direction: success arriving after a failure must not resurrect it
    uid2 = env.make_user("b@example.com")
    tid2 = env.setup_payout(uid2)
    env.process(tid2)
    webhook(env, "transfer.failed", payout_reference(tid2))
    assert webhook(env, "transfer.success", payout_reference(tid2)).json()["status"] == "duplicate"
    assert env.state(tid2).status == "Failed" and env.balance(uid=uid2) == 10_000_000
    with env.Session() as db:
        refs = db.scalars(select(func.count()).select_from(LedgerLine)).one()
    assert ledger_is_balanced(env) and refs > 0


def test_events_for_transfers_we_did_not_create_are_ignored(env):
    uid = env.make_user()
    env.setup_payout(uid)
    for ref in ("ps_d1ade5481ead405787556f7d804c1e12_2", "totally-unknown", "pspl_" + uuid.uuid4().hex):
        res = webhook(env, "transfer.success", ref)
        assert res.status_code == 200 and res.json()["status"] == "ignored", ref
    assert env.clearing() == 2_000_000 and env.payouts() == 0           # nothing was touched
    assert webhook(env, "transfer.success", "").json()["status"] == "ignored"


def test_transfer_webhooks_need_a_valid_signature(env):
    uid = env.make_user()
    tid = env.setup_payout(uid)
    env.process(tid)
    assert webhook(env, "transfer.success", payout_reference(tid), secret="sk_test_wrong").status_code == 401
    assert env.state(tid).status == "Pending"


# ====================================================================== uncertainty never double-pays
def test_timeout_after_paystack_created_the_transfer_is_resolved_by_verify_not_by_resending(env):
    uid = env.make_user()
    tid = env.setup_payout(uid)
    env.ps.initiate_mode, env.ps.initiate_status = "created_then_timeout", "success"
    res = env.process(tid)
    assert res.status == "pending" and env.state(tid).status == "Pending"          # we do NOT know: stay Pending, no ledger change
    assert env.clearing() == 2_000_000 and env.ps.initiated == 1
    env.ps.initiate_mode = "ok"
    assert env.process(tid).status == "settled"                                    # the next attempt FINDS it
    assert env.ps.initiated == 1                                                   # ...and never created a second transfer
    assert env.state(tid).status == "Success" and env.payouts() == 2_000_000


def test_a_transfer_that_already_exists_at_paystack_is_never_created_again(env):
    uid = env.make_user()
    tid = env.setup_payout(uid)
    env.ps.created[payout_reference(tid)] = {"status": "success", "amount": 2_000_000, "code": "TRF_old"}
    assert env.process(tid).status == "settled" and env.ps.initiated == 0 and env.ps.recipients == 0


def test_provider_outage_leaves_the_payout_pending_and_untouched(env):
    uid = env.make_user()
    tid = env.setup_payout(uid)
    env.ps.verify_down = True
    assert env.process(tid).status == "pending" and env.ps.initiated == 0
    env.ps.verify_down = False
    env.ps.initiate_mode = "down"
    assert env.process(tid).status == "pending"
    assert env.state(tid).status == "Pending" and env.clearing() == 2_000_000 and env.balance(uid=uid) == 8_000_000


def test_a_refusal_that_really_means_the_reference_exists_is_treated_as_found(env):
    uid = env.make_user()
    tid = env.setup_payout(uid)
    real_initiate = env.ps.initiate_transfer

    def racing_initiate(**kw):
        env.ps.created[kw["reference"]] = {"status": "pending", "amount": kw["amount_kobo"], "code": "TRF_race"}   # created by a concurrent worker
        raise TransferRejected("Transfer reference already used")

    env.ps.initiate_transfer = racing_initiate
    assert env.process(tid).status == "pending"                                   # found, not failed: the money must not be returned
    assert env.state(tid).status == "Pending" and env.clearing() == 2_000_000
    env.ps.initiate_transfer = real_initiate


# ====================================================================== OTP, guards, eligibility
def test_otp_is_finished_automatically_only_in_test_mode(env, monkeypatch):
    uid = env.make_user()
    tid = env.setup_payout(uid)
    env.ps.initiate_status = "otp"
    assert env.process(tid).status == "settled" and env.ps.finalized == 1          # test key: Paystack's documented 123456
    uid2 = env.make_user("b@example.com")
    tid2 = env.setup_payout(uid2)
    monkeypatch.setattr(transfer_service, "get_settings", lambda: KEY["live_allowed"])
    assert env.process(tid2).status == "pending" and env.ps.finalized == 1         # live key: never guesses an OTP
    assert "OTP" in env.state(tid2).note


def test_live_keys_are_blocked_unless_explicitly_allowed(env, monkeypatch):
    from app.core.config import Settings

    assert Settings(paystack_secret_key="sk_test_x").transfers_allowed is True
    assert Settings(paystack_secret_key="sk_live_x").transfers_allowed is False
    assert Settings(paystack_secret_key="sk_live_x", allow_live_transfers=True).transfers_allowed is True
    assert Settings(paystack_secret_key="").transfers_allowed is False
    uid = env.make_user()
    tid = env.setup_payout(uid)
    monkeypatch.setattr(transfer_service, "get_settings", lambda: KEY["live_blocked"])
    res = env.process(tid)
    assert res.status == "skipped" and env.ps.initiated == env.ps.verifies == env.ps.recipients == 0
    assert env.state(tid).status == "Pending"


def test_unverified_users_paused_or_deleted_beneficiaries(env):
    unverified = env.make_user("u@example.com")
    tid = env.setup_payout(unverified)
    with env.Session() as db:
        db.get(User, unverified).kyc_status = "RE_VERIFICATION_REQUIRED"
        db.commit()
    assert env.process(tid).status == "skipped" and env.ps.initiated == 0

    paused = env.make_user("p@example.com")
    tid2 = env.setup_payout(paused)
    with env.Session() as db:
        db.execute(Beneficiary.__table__.update().where(Beneficiary.user_id == paused).values(status="PAUSED"))
        db.commit()
    assert env.process(tid2).status == "skipped" and env.ps.initiated == 0 and env.state(tid2).status == "Pending"

    gone = env.make_user("g@example.com")
    tid3 = env.setup_payout(gone)
    with env.Session() as db:
        db.execute(SplitRule.__table__.delete().where(SplitRule.user_id == gone))
        db.execute(Beneficiary.__table__.delete().where(Beneficiary.user_id == gone))
        db.commit()
    res = env.process(tid3)
    assert res.status == "failed" and "no longer exists" in env.state(tid3).note and env.balance(uid=gone) == 10_000_000


def test_only_pending_payouts_are_processed(env):
    uid = env.make_user()
    tid = env.setup_payout(uid)
    env.ps.initiate_status = "success"
    env.process(tid)
    assert env.process(tid).status == "skipped"                                     # already finished
    with env.Session() as db:
        wallet_txn = db.scalar(select(Transaction.id).where(Transaction.kind == "SALARY_INFLOW"))
    assert env.process(wallet_txn).status == "skipped" and env.process(uuid.uuid4()).status == "skipped"


# ====================================================================== triggers
def test_run_now_sends_the_payout_in_the_background(env):
    uid = env.make_user()
    with env.Session() as db:
        b = Beneficiary(user_id=uid, name="Mum", category="Family", bank_name="Test Bank", bank_code="001", account_number="0000000000", account_name="MUM")
        db.add(b)
        db.flush()
        db.add(SplitRule(user_id=uid, name="Mum", priority=1, rule_type="FIXED_KOBO", value=500_000, destination_type="BENEFICIARY", beneficiary_id=b.id, status="ACTIVE"))
        db.commit()
        record_salary_inflow(db, user=db.get(User, uid), amount_kobo=5_000_000, ledger_reference="paystack:charge.success:rn1", source="PAYSTACK")
    env.current["id"] = uid
    env.ps.initiate_status = "success"
    res = env.client.post("/api/v1/allocations/run")
    assert res.status_code == 200
    assert env.ps.initiated == 1                                                    # sent right after the response
    with env.Session() as db:
        t = db.scalar(select(Transaction).where(Transaction.kind == "BENEFICIARY_PAYOUT"))
        assert t.status == "Success" and t.provider_reference.startswith("pspl_")
    detail = env.client.get(f"/api/v1/transactions/{t.id}").json()
    assert detail["receiptAvailable"] is True and env.client.get(f"/api/v1/transactions/{t.id}/receipt.pdf").status_code == 200


def test_failed_payout_has_no_receipt_and_explains_why(env):
    uid = env.make_user()
    tid = env.setup_payout(uid)
    env.ps.initiate_mode = "reject"
    env.process(tid)
    env.current["id"] = uid
    detail = env.client.get(f"/api/v1/transactions/{tid}").json()
    assert detail["status"] == "Failed" and "Insufficient balance" in detail["failureReason"] and detail["receiptAvailable"] is False
    assert env.client.get(f"/api/v1/transactions/{tid}/receipt.pdf").status_code == 409


def test_the_scheduler_sweep_sends_unsent_payouts_and_finishes_unfinished_ones(env):
    never_sent, in_flight = env.make_user("n@example.com"), env.make_user("i@example.com")
    t1, t2 = env.setup_payout(never_sent), env.setup_payout(in_flight)
    env.ps.created[payout_reference(t2)] = {"status": "success", "amount": 2_000_000, "code": "TRF_x"}   # finished at Paystack, webhook never came
    env.ps.initiate_status = "success"
    report = scheduler.run_recovery_sweep(env.Session, now=datetime.now(timezone.utc))
    assert report.payouts_processed == 2 and report.errors == 0
    assert env.state(t1).status == "Success" and env.state(t2).status == "Success"
    assert env.ps.initiated == 1 and ledger_is_balanced(env)                        # only the never-sent one was created
    assert scheduler.run_recovery_sweep(env.Session, now=datetime.now(timezone.utc)).payouts_processed == 0


def test_a_paystack_outage_during_the_sweep_is_not_an_error_and_loses_nothing(env):
    uid = env.make_user()
    tid = env.setup_payout(uid)
    env.ps.verify_down = True
    report = scheduler.run_recovery_sweep(env.Session, now=datetime.now(timezone.utc))
    assert report.errors == 0 and report.payouts_processed == 0 and env.state(tid).status == "Pending" and env.clearing() == 2_000_000


# ====================================================================== provider adapter (HTTP mocked)
def test_paystack_adapter_maps_transfer_responses(monkeypatch):
    import httpx

    from app.providers.paystack import PaystackProvider

    def respond(status, payload):
        monkeypatch.setattr(httpx, "request", lambda m, url, **kw: httpx.Response(status, json=payload, request=httpx.Request(m, url)))

    p = PaystackProvider(secret_key="sk_test_x")
    respond(200, {"data": {"recipient_code": "RCP_1"}})
    assert p.create_transfer_recipient("MUM", "0000000000", "001") == "RCP_1"
    respond(200, {"data": {"reference": "r1", "status": "otp", "transfer_code": "TRF_1", "amount": 5000}})
    assert p.initiate_transfer(recipient_code="RCP_1", amount_kobo=5000, reference="r1", reason="x") == TransferResult("r1", "otp", "TRF_1", 5000)
    respond(400, {"message": "Your balance is not enough to fulfil this request"})
    with pytest.raises(TransferRejected, match="balance"):
        p.initiate_transfer(recipient_code="RCP_1", amount_kobo=5000, reference="r1", reason="x")
    for code in (401, 403, 429, 500, 503):
        respond(code, {})
        with pytest.raises(ProviderError):
            p.initiate_transfer(recipient_code="RCP_1", amount_kobo=5000, reference="r1", reason="x")   # uncertain, never 'rejected'
    respond(404, {"message": "Transfer not found"})
    with pytest.raises(TransferNotFound):
        p.verify_transfer("nope")
    respond(200, {"data": {"reference": "r1", "status": "success", "transfer_code": "TRF_1", "amount": 5000}})
    assert p.verify_transfer("r1").status == "success"
    assert transfer_service.classify("success") == "SUCCESS" and transfer_service.classify("failed") == "FAILED"
    assert transfer_service.classify("reversed") == "REVERSED"
    assert all(transfer_service.classify(x) == "PENDING" for x in ("pending", "processing", "queued", "otp", "received", "", "weird-new-status"))


def test_deleting_the_beneficiary_after_paystack_took_the_transfer_never_refunds_it(env):
    """Regression: money that already left (or is in flight) must not be refunded to the salary account too."""
    uid = env.make_user("late@example.com")
    tid = env.setup_payout(uid)
    assert env.process(tid).status == "pending"            # Paystack accepted it and is processing
    with env.Session() as db:
        db.execute(SplitRule.__table__.delete().where(SplitRule.user_id == uid))
        db.execute(Beneficiary.__table__.delete().where(Beneficiary.user_id == uid))
        db.commit()
    assert env.process(tid).status == "pending" and env.state(tid).status == "Pending"   # still in flight: wait
    env.ps.created[next(iter(env.ps.created))]["status"] = "success"
    assert env.process(tid).status == "settled" and env.state(tid).status == "Success"
    assert ledger_is_balanced(env)
