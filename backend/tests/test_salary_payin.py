from __future__ import annotations

import hashlib
import hmac
import json
import uuid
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
from app.models.ledger import Account, AccountType, JournalEntry, LedgerLine, LineEntryType
from app.models.payment import Transaction
from app.models.user import Notification, User
from app.providers.email import EmailDeliveryError
from app.providers.paystack import ProviderError, TransactionNotFound, VerifiedTransaction, get_transaction_verifier
from app.services import salary_service
from app.services.salary_service import SYSTEM_FUNDING_ACCOUNT_NUMBER, record_salary_inflow

SECRET = "sk_test_unit_secret"
DVA = "1238599181"


class FakeVerifier:
    def __init__(self):
        self.calls = 0
        self.mode = "ok"
        self.override: dict | None = None

    def verify_transaction(self, reference):
        self.calls += 1
        if self.mode == "down":
            raise ProviderError("Paystack is temporarily unavailable")
        if self.mode == "missing":
            raise TransactionNotFound(reference)
        base = {"reference": reference, "status": "success", "amount_kobo": self.amount, "currency": "NGN"}
        return VerifiedTransaction(**{**base, **(self.override or {})})

    amount = 0


class FakeEmail:
    def __init__(self):
        self.sent = []
        self.fail = False

    async def send_salary_received_email(self, email, amount_kobo, sandbox=False):
        if self.fail:
            raise EmailDeliveryError("boom")
        self.sent.append((email, amount_kobo, sandbox))

    async def send_kyc_status_email(self, *a, **k):
        return None


@pytest.fixture
def env(monkeypatch):
    import app.api.v1.allocation as allocation_module
    import app.api.v1.webhooks as webhooks_module

    settings = SimpleNamespace(paystack_secret_key=SECRET, app_env="development", didit_webhook_secret="x")
    monkeypatch.setattr(webhooks_module, "get_settings", lambda: settings)
    monkeypatch.setattr(allocation_module, "get_settings", lambda: settings)
    email = FakeEmail()
    monkeypatch.setattr(salary_service, "email_provider", email)
    verifier = FakeVerifier()

    engine = create_engine("sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    current = {"id": None}

    def make_user(email_addr="a@example.com", kyc="APPROVED", dva=DVA, code="CUS_abc"):
        with Session() as db:
            u = User(full_name="Ada Obi", email=email_addr, password_hash="x", is_email_verified=True, kyc_status=kyc,
                     dva_account_number=dva, paystack_customer_code=code, phone="0803")
            db.add(u)
            db.flush()
            db.add(Account(user_id=u.id, account_type=AccountType.SALARY, account_number="PS" + uuid.uuid4().hex[:18]))
            db.commit()
            return u.id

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
    app.dependency_overrides[get_transaction_verifier] = lambda: verifier
    limiter.reset()
    with TestClient(app) as client:
        yield client, Session, make_user, current, verifier, email, settings
    for dep in (get_db, get_verified_user, get_transaction_verifier):
        app.dependency_overrides.pop(dep, None)
    Base.metadata.drop_all(engine)
    engine.dispose()


def charge(reference="ref_001", amount=50_000_000, **over):
    data = {"reference": reference, "amount": amount, "currency": "NGN", "status": "success", "channel": "dedicated_nuban",
            "customer": {"customer_code": "CUS_abc", "email": "ada@example.com"},
            "authorization": {"channel": "dedicated_nuban", "receiver_bank_account_number": DVA}}
    data.update(over)
    return {"event": "charge.success", "data": data}


def post(client, body, secret=SECRET):
    raw = json.dumps(body).encode()
    sig = hmac.new(secret.encode(), raw, hashlib.sha512).hexdigest()
    return client.post("/api/v1/webhooks/paystack", content=raw, headers={"x-paystack-signature": sig, "content-type": "application/json"})


def balance(Session, uid):
    with Session() as db:
        return salary_service.salary_balance_kobo(db, uid)


def arm(verifier, amount):
    verifier.amount = amount


# ---------------------------------------------------------------- webhook: happy path
def test_charge_success_credits_salary_with_balanced_ledger_and_records_everything(env):
    client, Session, make_user, _, verifier, email, _ = env
    uid = make_user()
    arm(verifier, 50_000_000)
    res = post(client, charge())
    assert res.status_code == 200 and res.json()["status"] == "processed"
    assert balance(Session, uid) == 50_000_000
    with Session() as db:
        txn = db.scalar(select(Transaction))
        assert (txn.kind, txn.status, txn.amount_kobo, txn.signed_display_kobo) == ("SALARY_INFLOW", "Success", 50_000_000, 50_000_000)
        assert txn.provider_reference == "ref_001" and txn.journal_entry_id is not None
        lines = db.scalars(select(LedgerLine).where(LedgerLine.journal_entry_id == txn.journal_entry_id)).all()
        debit = sum(l.amount_kobo for l in lines if l.entry_type == LineEntryType.DEBIT)
        credit = sum(l.amount_kobo for l in lines if l.entry_type == LineEntryType.CREDIT)
        assert debit == credit == 50_000_000
        assert db.scalar(select(Notification.id).where(Notification.user_id == uid)) is not None
        assert db.scalar(select(AuditLog.id).where(AuditLog.action == "SALARY_RECEIVED")) is not None
    assert email.sent == [("a@example.com", 50_000_000, False)]


def test_duplicate_delivery_credits_once_and_skips_the_paystack_call(env):
    client, Session, make_user, _, verifier, email, _ = env
    uid = make_user()
    arm(verifier, 50_000_000)
    assert post(client, charge()).json()["status"] == "processed"
    calls = verifier.calls
    for _ in range(3):
        assert post(client, charge()).json()["status"] == "duplicate"
    assert balance(Session, uid) == 50_000_000
    assert verifier.calls == calls and len(email.sent) == 1
    with Session() as db:
        assert db.scalar(select(func.count()).select_from(Transaction)) == 1
        assert db.scalar(select(func.count()).select_from(JournalEntry)) == 1


def test_two_different_payments_both_credit(env):
    client, Session, make_user, _, verifier, _, _ = env
    uid = make_user()
    arm(verifier, 100)
    post(client, charge("r1", 100))
    arm(verifier, 250)
    post(client, charge("r2", 250))
    assert balance(Session, uid) == 350
    with Session() as db:  # one shared system funding account, not one per payment
        assert db.scalar(select(func.count()).select_from(Account).where(Account.account_number == SYSTEM_FUNDING_ACCOUNT_NUMBER)) == 1


def test_matches_by_dedicated_account_number_when_customer_code_is_absent(env):
    client, Session, make_user, _, verifier, _, _ = env
    uid = make_user()
    arm(verifier, 700)
    body = charge("r9", 700, customer={})
    assert post(client, body).json()["status"] == "processed" and balance(Session, uid) == 700


def test_money_that_arrived_is_recorded_even_if_kyc_is_no_longer_approved(env):
    client, Session, make_user, _, verifier, _, _ = env
    uid = make_user(kyc="RE_VERIFICATION_REQUIRED")
    arm(verifier, 900)
    assert post(client, charge("r7", 900)).json()["status"] == "processed"
    assert balance(Session, uid) == 900


# ---------------------------------------------------------------- webhook: things that must NOT credit
@pytest.mark.parametrize(
    "mutation, reason",
    [
        ({"customer": {"customer_code": "CUS_nobody"}, "authorization": {}}, "unmatched_customer"),
        ({"currency": "USD"}, "unsupported_currency"),
        ({"status": "failed"}, "not_successful"),
    ],
)
def test_ignored_payments_return_200_leave_an_audit_row_and_credit_nothing(env, mutation, reason):
    client, Session, make_user, _, verifier, email, _ = env
    uid = make_user()
    arm(verifier, 50_000_000)
    res = post(client, charge(**mutation))
    assert res.status_code == 200 and res.json() == {"status": "ignored", "reason": reason}
    assert balance(Session, uid) == 0 and email.sent == []
    with Session() as db:
        assert db.scalar(select(AuditLog.metadata_json).where(AuditLog.action == "PAYSTACK_CHARGE_IGNORED"))["reason"] == reason


def test_email_alone_never_identifies_a_user(env):
    client, Session, make_user, _, verifier, _, _ = env
    uid = make_user("victim@example.com")
    arm(verifier, 500)
    res = post(client, charge("r3", 500, customer={"email": "victim@example.com"}, authorization={}, channel="dedicated_nuban"))
    assert res.json()["reason"] == "unmatched_customer" and balance(Session, uid) == 0


def test_a_card_payment_by_a_known_customer_is_not_salary(env):
    client, Session, make_user, _, verifier, _, _ = env
    uid = make_user()
    arm(verifier, 500)
    res = post(client, charge("r4", 500, channel="card", authorization={"channel": "card"}))
    assert res.json()["reason"] == "not_a_dedicated_account_payment" and balance(Session, uid) == 0


def test_code_and_account_pointing_at_different_users_is_refused(env):
    client, Session, make_user, _, verifier, _, _ = env
    a = make_user("a@example.com", dva="1111111111", code="CUS_a")
    b = make_user("b@example.com", dva="2222222222", code="CUS_b")
    arm(verifier, 500)
    body = charge("r5", 500, customer={"customer_code": "CUS_a"}, authorization={"receiver_bank_account_number": "2222222222"})
    assert post(client, body).json()["reason"] == "conflicting_identity"
    assert balance(Session, a) == balance(Session, b) == 0


def test_invalid_payload_is_422_and_bad_signature_is_401(env):
    client, Session, make_user, _, verifier, _, _ = env
    make_user()
    for bad in ({"reference": "", "amount": 5}, {"reference": "x", "amount": 0}, {"reference": "x", "amount": 10.5}):
        assert post(client, charge(**bad)).status_code == 422
    too_long = post(client, charge(reference="x" * 90, amount=5))  # acknowledged, so Paystack stops retrying it
    assert too_long.status_code == 200 and too_long.json()["reason"] == "reference_too_long"
    assert post(client, charge(), secret="sk_test_wrong").status_code == 401


# ---------------------------------------------------------------- webhook: Paystack verification
def test_unknown_reference_at_paystack_is_not_credited(env):
    client, Session, make_user, _, verifier, _, _ = env
    uid = make_user()
    verifier.mode = "missing"
    assert post(client, charge()).json()["reason"] == "reference_not_found_at_paystack"
    assert balance(Session, uid) == 0


@pytest.mark.parametrize("override", [{"amount_kobo": 1}, {"status": "failed"}, {"currency": "USD"}])
def test_verification_mismatch_is_not_credited(env, override):
    client, Session, make_user, _, verifier, _, _ = env
    uid = make_user()
    arm(verifier, 50_000_000)
    verifier.override = override
    assert post(client, charge()).json()["reason"] == "verification_mismatch"
    assert balance(Session, uid) == 0


def test_paystack_outage_returns_503_so_paystack_retries_and_the_retry_succeeds(env):
    client, Session, make_user, _, verifier, _, _ = env
    uid = make_user()
    arm(verifier, 50_000_000)
    verifier.mode = "down"
    assert post(client, charge()).status_code == 503 and balance(Session, uid) == 0
    verifier.mode = "ok"
    assert post(client, charge()).json()["status"] == "processed" and balance(Session, uid) == 50_000_000


def test_email_is_scheduled_as_a_background_task_not_awaited_inline(env, monkeypatch):
    """A slow email provider must not slow the webhook reply (Paystack retries slow endpoints)."""
    from starlette.background import BackgroundTasks

    client, Session, make_user, _, verifier, email, _ = env
    make_user()
    arm(verifier, 100)
    scheduled = []
    real_add = BackgroundTasks.add_task
    monkeypatch.setattr(BackgroundTasks, "add_task", lambda self, func, *a, **k: (scheduled.append(func.__name__), real_add(self, func, *a, **k))[1])
    assert post(client, charge("bg1", 100)).json()["status"] == "processed"
    assert scheduled == ["send_salary_email", "auto_split_in_background", "dispatch_payouts_in_background"]  # all deferred until after the 200
    assert email.sent == [("a@example.com", 100, False)]  # delivered by the task after the response
    scheduled.clear()
    assert post(client, charge("bg1", 100)).json()["status"] == "duplicate"
    assert scheduled == []  # a duplicate delivery sends no second email


def test_email_failure_or_opt_out_never_blocks_the_credit(env):
    client, Session, make_user, _, verifier, email, _ = env
    uid = make_user()
    arm(verifier, 100)
    email.fail = True
    assert post(client, charge("e1", 100)).json()["status"] == "processed"
    email.fail = False
    with Session() as db:
        u = db.get(User, uid)
        u.notification_prefs = {"email": {"salaryReceived": False}}
        db.commit()
    arm(verifier, 200)
    assert post(client, charge("e2", 200)).json()["status"] == "processed"
    assert email.sent == [] and balance(Session, uid) == 300


# ---------------------------------------------------------------- the shared service
def test_service_is_idempotent_even_if_two_deliveries_race_past_the_pre_check(env, monkeypatch):
    _, Session, make_user, _, _, _, _ = env
    uid = make_user()
    with Session() as db:
        user = db.get(User, uid)
        first = record_salary_inflow(db, user=user, amount_kobo=1000, ledger_reference="paystack:charge.success:race", source="PAYSTACK")
        assert first.status == "posted"
        # pretend the duplicate pre-check missed it (a concurrent request): the database must still refuse a second credit
        monkeypatch.setattr(salary_service, "ledger_reference_exists", lambda *_: False)
        second = record_salary_inflow(db, user=user, amount_kobo=1000, ledger_reference="paystack:charge.success:race", source="PAYSTACK")
        assert second.status == "duplicate" and second.salary_balance_kobo == 1000
        assert second.transaction_id == first.transaction_id


def test_service_rejects_bad_amounts_and_references(env):
    _, Session, make_user, _, _, _, _ = env
    uid = make_user()
    with Session() as db:
        user = db.get(User, uid)
        for bad in (0, -5, 10.5, True):
            with pytest.raises(ValueError):
                record_salary_inflow(db, user=user, amount_kobo=bad, ledger_reference="r", source="PAYSTACK")
        with pytest.raises(ValueError):
            record_salary_inflow(db, user=user, amount_kobo=5, ledger_reference="r" * 101, source="PAYSTACK")


# ---------------------------------------------------------------- simulate
def test_simulate_credits_through_the_same_path_and_is_labelled_sandbox(env):
    client, Session, make_user, current, _, email, _ = env
    uid = make_user()
    current["id"] = uid
    res = client.post("/api/v1/pay-in/simulate", json={"amountKobo": 85_000_000})
    assert res.status_code == 200
    body = res.json()
    assert body["source"] == "SANDBOX" and body["salaryBalanceKobo"] == 85_000_000 and body["duplicate"] is False
    with Session() as db:
        txn = db.scalar(select(Transaction))
        assert txn.kind == "SALARY_INFLOW" and "Sandbox" in txn.note and txn.reference.startswith("sim:")
    assert email.sent == [("a@example.com", 85_000_000, True)]


def test_simulate_idempotency_key_returns_the_original_transaction(env):
    client, Session, make_user, current, _, _, _ = env
    uid = make_user()
    current["id"] = uid
    h = {"Idempotency-Key": "abc123"}
    first = client.post("/api/v1/pay-in/simulate", json={"amountKobo": 1000}, headers=h).json()
    again = client.post("/api/v1/pay-in/simulate", json={"amountKobo": 1000}, headers=h).json()
    assert again["duplicate"] is True and again["transactionId"] == first["transactionId"] != ""
    assert balance(Session, uid) == 1000
    client.post("/api/v1/pay-in/simulate", json={"amountKobo": 1000})
    client.post("/api/v1/pay-in/simulate", json={"amountKobo": 1000})
    assert balance(Session, uid) == 3000  # without a key every click is a new payment


def test_simulate_requires_approved_kyc_and_is_off_in_production_and_validates_amount(env):
    client, Session, make_user, current, _, _, settings = env
    current["id"] = make_user(kyc="IN_PROGRESS")
    assert client.post("/api/v1/pay-in/simulate", json={"amountKobo": 1000}).status_code == 403
    current["id"] = make_user("ok@example.com", dva="999", code="CUS_ok")
    for bad in (0, -1, 10.5, 10_000_000_001, "100"):
        assert client.post("/api/v1/pay-in/simulate", json={"amountKobo": bad}).status_code == 422
    assert client.post("/api/v1/pay-in/simulate", json={"amountKobo": 1000, "extra": 1}).status_code == 422
    settings.app_env = "production"
    assert client.post("/api/v1/pay-in/simulate", json={"amountKobo": 1000}).status_code == 404


# ---------------------------------------------------------------- Paystack verify adapter (HTTP mocked)
def test_verify_transaction_adapter_parses_and_maps_errors(monkeypatch):
    import httpx

    from app.providers.paystack import PaystackProvider

    def respond(status, payload):
        monkeypatch.setattr(httpx, "request", lambda m, url, **kw: httpx.Response(status, json=payload, request=httpx.Request(m, url)))

    p = PaystackProvider(secret_key="sk_test_x")
    respond(200, {"data": {"reference": "r1", "status": "success", "amount": 5000, "currency": "NGN"}})
    assert p.verify_transaction("r1") == VerifiedTransaction("r1", "success", 5000, "NGN")
    respond(404, {"message": "Transaction reference not found"})
    with pytest.raises(TransactionNotFound):
        p.verify_transaction("nope")
    for status in (401, 403, 429, 500, 503):
        respond(status, {})
        with pytest.raises(ProviderError):
            p.verify_transaction("r1")
    respond(200, {"data": {"status": "success", "amount": "5000"}})  # amount must be an integer
    with pytest.raises(ProviderError):
        p.verify_transaction("r1")
    seen = []
    monkeypatch.setattr(httpx, "request", lambda m, url, **kw: seen.append(url) or httpx.Response(200, json={"data": {"status": "success", "amount": 1, "currency": "NGN"}}, request=httpx.Request(m, url)))
    p.verify_transaction("a/b?c=d")
    assert "a%2Fb%3Fc%3Dd" in seen[0]  # the reference is URL-encoded, so it cannot alter the path


def test_bootstrap_returns_real_transactions_balance_and_dva_details(env):
    client, Session, make_user, current, _, _, _ = env
    uid = make_user()
    with Session() as db:
        u = db.get(User, uid)
        u.dva_status, u.dva_bank_name, u.dva_account_name = "ACTIVE", "Test Bank", "TEST-MANAGED-ACCOUNT"
        db.commit()
    current["id"] = uid
    client.post("/api/v1/pay-in/simulate", json={"amountKobo": 123_456})
    boot = client.get("/api/v1/bootstrap").json()
    assert boot["salaryBalanceKobo"] == 123_456
    assert boot["user"]["dvaStatus"] == "ACTIVE" and boot["user"]["dvaAccountNumber"] == DVA
    assert boot["user"]["dvaBankName"] == "Test Bank"
    (txn,) = boot["transactions"]
    assert txn["kind"] == "SALARY_INFLOW" and txn["status"] == "Success"
    assert txn["amountKobo"] == txn["signedDisplayKobo"] == 123_456 and txn["dateIso"]


def test_webhook_auto_splits_the_salary_after_replying_and_leaves_a_second_payment(env):
    """The split runs as a background task (own session): the 200 never waits for it."""
    from app.models.payment import Wallet
    from app.models.rule import SplitExecution, SplitRule

    client, Session, make_user, _, verifier, _, _ = env
    uid = make_user()
    with Session() as db:
        acc = Account(user_id=uid, account_type=AccountType.SAVINGS_WALLET, account_number="PS" + uuid.uuid4().hex[:18])
        db.add(acc)
        db.flush()
        w = Wallet(user_id=uid, account_id=acc.id, name="Rent", category="Savings")
        db.add(w)
        db.flush()
        db.add(SplitRule(user_id=uid, name="10%", priority=1, rule_type="PERCENT_OF_SALARY", value=10, destination_type="WALLET",
                         target_wallet_id=w.id, status="ACTIVE"))
        db.commit()
    arm(verifier, 10_000)
    assert post(client, charge("pay1", 10_000)).json()["status"] == "processed"
    arm(verifier, 4_000)
    assert post(client, charge("pay2", 4_000)).json()["status"] == "processed"      # the "other" payment
    assert post(client, charge("pay1", 10_000)).json()["status"] == "duplicate"     # redelivery: no second split
    with Session() as db:
        runs = db.scalars(select(SplitExecution)).all()
        assert len(runs) == 1 and runs[0].trigger_type == "AUTOMATIC" and runs[0].salary_amount_kobo == 10_000
    assert balance(Session, uid) == 14_000 - 1_000                                   # only the salary was split
