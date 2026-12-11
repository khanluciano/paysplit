"""Idempotency, webhook security, auth and KYC gating, proved on a real PostgreSQL (see conftest.py)."""
from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import threading
import time
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from app.api.deps import get_db
from app.core.rate_limit import limiter
from app.main import app
from app.models.audit_log import AuditLog
from app.models.ledger import JournalEntry
from app.models.payment import Transaction
from app.models.rule import SplitExecution
from app.models.user import EmailVerificationCode, Notification, User
from app.providers.paystack import get_bank_directory, get_dva_provider, get_transaction_verifier
from app.services import dva_service, salary_service, scheduler, split_service, transfer_service
from app.services.transfer_service import payout_reference
from tests.pg_kit import (
    DIDIT_SECRET, PASSWORD, PAYSTACK_SECRET, FakeDva, FakeEmail, FakeTransfers, FakeVerifier, Kit, charge_event,
    paystack_signature, settings_namespace,
)

pytestmark = pytest.mark.usefixtures("pg_engine")


class FakeDirectory:
    def list_banks(self):
        return []

    def resolve_account(self, account_number, bank_code):
        return "RESOLVED NAME"


@pytest.fixture
def world(pg, monkeypatch):
    import app.api.v1.allocation as allocation_module
    import app.api.v1.auth as auth_module
    import app.api.v1.webhooks as webhooks_module
    import app.providers.email as email_module
    import app.providers.paystack as paystack_module

    settings = settings_namespace()
    for mod in (webhooks_module, auth_module, allocation_module, transfer_service, dva_service):
        monkeypatch.setattr(mod, "get_settings", lambda: settings)
    monkeypatch.setattr("app.core.security.get_settings", lambda: settings)
    mail, verifier, dva, transfers = FakeEmail(), FakeVerifier(), FakeDva(), FakeTransfers()
    for mod in (auth_module, webhooks_module, salary_service, split_service, email_module):
        monkeypatch.setattr(mod, "email_provider", mail)
    monkeypatch.setattr(webhooks_module, "get_dva_provider", lambda: dva)
    monkeypatch.setattr(paystack_module, "get_transfer_provider", lambda: transfers)

    def override_db():
        db = pg()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    app.dependency_overrides[get_transaction_verifier] = lambda: verifier
    app.dependency_overrides[get_dva_provider] = lambda: dva
    app.dependency_overrides[get_bank_directory] = lambda: FakeDirectory()
    limiter.reset()

    class W:
        pass

    w = W()
    w.kit, w.mail, w.verifier, w.dva, w.transfers, w.Session = Kit(pg), mail, verifier, dva, transfers, pg
    yield w
    for dep in (get_db, get_transaction_verifier, get_dva_provider, get_bank_directory):
        app.dependency_overrides.pop(dep, None)


def in_threads(n, fn):
    """Run fn(i) in n threads released at the same instant. Returns their results."""
    barrier, results, errors = threading.Barrier(n), [None] * n, []

    def runner(i):
        try:
            barrier.wait()
            results[i] = fn(i)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=runner, args=(i,)) for i in range(n)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors, errors
    return results


def post_charge(client, reference, amount, code, account, secret=PAYSTACK_SECRET):
    raw = json.dumps(charge_event(reference, amount, customer_code=code, account=account)).encode()
    return client.post("/api/v1/webhooks/paystack", content=raw, headers={"x-paystack-signature": paystack_signature(raw, secret), "content-type": "application/json"})


def dva_user(w, email="a@example.com", account="1234567890", code="CUS_a", **fields):
    uid = w.kit.user(email, dva_account_number=account, paystack_customer_code=code, dva_status="ACTIVE", **fields)
    return uid


def login(client, email):
    res = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['accessToken']}"}


# ============================================================ Paystack salary webhook
def test_the_same_payment_delivered_eight_times_at_once_credits_exactly_once(world):
    uid = dva_user(world)
    world.verifier.amounts["pay_1"] = 5_000_000

    def deliver(_):
        with TestClient(app) as client:
            r = post_charge(client, "pay_1", 5_000_000, "CUS_a", "1234567890")
            return r.status_code, r.json()["status"]

    results = in_threads(8, deliver)
    assert all(code == 200 for code, _ in results)
    assert sorted(s for _, s in results).count("processed") == 1                   # one winner...
    assert set(s for _, s in results) <= {"processed", "duplicate"}               # ...everyone else sees a duplicate, never an error
    assert world.kit.salary(uid) == 5_000_000
    assert world.kit.count(JournalEntry, JournalEntry.reference == "paystack:charge.success:pay_1") == 1
    assert world.kit.count(Transaction, Transaction.kind == "SALARY_INFLOW") == 1
    assert world.kit.totals()[0] == world.kit.totals()[1]


def test_distinct_payments_each_credit_once_and_a_redelivery_storm_changes_nothing(world):
    uid = dva_user(world)
    with TestClient(app) as client:
        for ref, amount in (("p1", 1_000), ("p2", 2_500), ("p3", 400)):
            world.verifier.amounts[ref] = amount
            assert post_charge(client, ref, amount, "CUS_a", "1234567890").json()["status"] == "processed"
        for _ in range(3):
            for ref, amount in (("p1", 1_000), ("p2", 2_500), ("p3", 400)):
                assert post_charge(client, ref, amount, "CUS_a", "1234567890").json()["status"] == "duplicate"
    assert world.kit.salary(uid) == 3_900 and world.kit.count(Transaction) == 3


def test_a_signed_webhook_for_the_wrong_secret_or_tampered_body_credits_nothing(world):
    uid = dva_user(world)
    world.verifier.amounts["x1"] = 1_000
    with TestClient(app) as client:
        assert post_charge(client, "x1", 1_000, "CUS_a", "1234567890", secret="sk_test_someone_else").status_code == 401
        raw = json.dumps(charge_event("x1", 1_000, customer_code="CUS_a", account="1234567890")).encode()
        sig = paystack_signature(raw)
        tampered = raw.replace(b"1000", b"9000")
        assert client.post("/api/v1/webhooks/paystack", content=tampered, headers={"x-paystack-signature": sig}).status_code == 401
        assert client.post("/api/v1/webhooks/paystack", content=raw).status_code == 401
    assert world.kit.salary(uid) == 0


def test_sandbox_pay_in_with_one_idempotency_key_sent_six_times_at_once_credits_once(world):
    uid = world.kit.user("a@example.com")
    with TestClient(app) as warm:
        headers = login(warm, "a@example.com")

    def go(_):
        with TestClient(app) as client:
            r = client.post("/api/v1/pay-in/simulate", headers={**headers, "Idempotency-Key": "one-click"}, json={"amountKobo": 123_000})
            return r.status_code, r.json()["duplicate"]

    results = in_threads(6, go)
    assert all(code == 200 for code, _ in results) and [d for _, d in results].count(False) == 1
    assert world.kit.salary(uid) == 123_000 and world.kit.count(Transaction) == 1


# ============================================================ one salary, one split
def test_webhook_scheduler_and_redeliveries_racing_still_split_the_salary_exactly_once(world):
    uid = dva_user(world)
    wid = world.kit.wallet(uid)
    world.kit.rule(uid, wallet=wid, value=1_000_000)
    world.verifier.amounts["race_1"] = 10_000_000

    def race(i):
        if i < 3:                                           # three deliveries of the same payment
            with TestClient(app) as client:
                return post_charge(client, "race_1", 10_000_000, "CUS_a", "1234567890").json()["status"]
        return scheduler.run_recovery_sweep(world.Session, now=datetime.now(timezone.utc)).splits_executed   # three sweeps

    in_threads(6, race)
    deadline = time.time() + 15
    while world.kit.count(SplitExecution) == 0 and time.time() < deadline:
        time.sleep(0.2)
    scheduler.run_recovery_sweep(world.Session, now=datetime.now(timezone.utc))        # one more, after the dust settles
    assert world.kit.count(SplitExecution) == 1                                          # never two runs for one salary
    assert world.kit.wallet_balance(wid) == 1_000_000 and world.kit.salary(uid) == 9_000_000
    assert world.kit.totals()[0] == world.kit.totals()[1]


# ============================================================ transfer webhooks
def test_conflicting_transfer_webhooks_sent_together_settle_the_payout_exactly_one_way(world):
    uid = world.kit.user("a@example.com")
    world.kit.rule(uid, beneficiary=world.kit.beneficiary(uid), value=2_000_000)
    world.kit.pay(uid, 10_000_000)
    assert world.kit.run(uid).status == "executed"
    with world.Session() as db:
        tid = db.scalar(select(Transaction.id).where(Transaction.kind == "BENEFICIARY_PAYOUT"))
    ref = payout_reference(tid)

    def send(i):
        event = "transfer.success" if i % 2 == 0 else "transfer.failed"
        raw = json.dumps({"event": event, "data": {"reference": ref, "reason": "bank said no"}}).encode()
        with TestClient(app) as client:
            r = client.post("/api/v1/webhooks/paystack", content=raw, headers={"x-paystack-signature": paystack_signature(raw)})
            return r.status_code, r.json()["status"]

    results = in_threads(8, send)
    assert all(code == 200 for code, _ in results) and [s for _, s in results].count("processed") == 1
    with world.Session() as db:
        final = db.get(Transaction, tid).status
        settle = db.scalar(select(func.count()).select_from(JournalEntry).where(JournalEntry.reference == f"payout-settle:{tid}"))
        reverse = db.scalar(select(func.count()).select_from(JournalEntry).where(JournalEntry.reference == f"payout-reversal:{tid}"))
    assert (final, settle, reverse) in (("Success", 1, 0), ("Failed", 0, 1))              # one outcome, never both
    assert world.kit.balance_of(salary_service.CLEARING_ACCOUNT_NUMBER) == 0
    assert world.kit.salary(uid) == (8_000_000 if final == "Success" else 10_000_000)
    assert world.kit.totals()[0] == world.kit.totals()[1]


def test_two_workers_sending_the_same_payout_create_one_transfer(world):
    uid = world.kit.user("a@example.com")
    world.kit.rule(uid, beneficiary=world.kit.beneficiary(uid), value=500_000)
    world.kit.pay(uid, 2_000_000)
    world.kit.run(uid)
    with world.Session() as db:
        tid = db.scalar(select(Transaction.id).where(Transaction.kind == "BENEFICIARY_PAYOUT"))

    def send(_):
        with world.Session() as db:
            return transfer_service.process_payout(db, tid, world.transfers).status

    statuses = in_threads(6, send)
    assert world.transfers.initiated == 1                                                  # Paystack was asked once
    assert "skipped" in statuses or statuses.count("pending") >= 1


# ============================================================ dedicated account
def test_provisioning_a_dedicated_account_from_four_threads_creates_one(world):
    uid = world.kit.user("a@example.com")

    def go(_):
        with world.Session() as db:
            return dva_service.provision_dva_for_user(db, db.get(User, uid), world.dva).status

    statuses = in_threads(4, go)
    assert statuses.count("ACTIVE") == 1 and set(statuses) <= {"ACTIVE", "ALREADY"}
    assert (world.dva.customers, world.dva.accounts) == (1, 1)
    with world.Session() as db:
        assert db.get(User, uid).dva_account_number == "9900000001"


# ============================================================ Didit webhook + KYC gating
def didit(client, payload, *, secret=DIDIT_SECRET, ts=None):
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    sig = hmac.new(secret.encode(), canonical, hashlib.sha256).hexdigest()
    return client.post("/api/v1/webhooks/didit", json=payload, headers={"X-Signature-V2": sig, "X-Timestamp": str(ts or int(time.time()))})


def test_didit_signature_timestamp_and_tampering_are_enforced(world):
    uid = world.kit.user("a@example.com", kyc="IN_PROGRESS")
    payload = {"session_id": "s1", "status": "Approved", "vendor_data": str(uid)}
    with TestClient(app) as client:
        assert didit(client, payload, secret="not-the-secret").status_code == 401
        assert didit(client, payload, ts=int(time.time()) - 400).status_code == 401           # too old: replay window
        assert client.post("/api/v1/webhooks/didit", json=payload).status_code == 401           # unsigned
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        sig = hmac.new(DIDIT_SECRET.encode(), canonical, hashlib.sha256).hexdigest()
        forged = {**payload, "status": "Approved", "vendor_data": str(uuid.uuid4())}
        assert client.post("/api/v1/webhooks/didit", json=forged, headers={"X-Signature-V2": sig, "X-Timestamp": str(int(time.time()))}).status_code == 401
    with world.Session() as db:
        assert db.get(User, uid).kyc_status == "IN_PROGRESS"                                    # nothing changed


def test_kyc_gates_money_movement_until_didit_approves_and_approval_is_idempotent(world):
    uid = world.kit.user("a@example.com", kyc="IN_PROGRESS")
    wid = world.kit.wallet(uid)
    world.kit.rule(uid, wallet=wid, value=100, status="DRAFT")
    with TestClient(app) as client:
        h = login(client, "a@example.com")
        # before approval: configure freely, but nothing that moves or activates money
        assert client.post("/api/v1/allocations/run", headers=h).status_code == 403
        assert client.post("/api/v1/pay-in/simulate", headers=h, json={"amountKobo": 1_000}).status_code == 403
        assert client.post(f"/api/v1/wallets/{wid}/move-to-salary", headers=h, json={"amountKobo": 1}).status_code == 403
        with world.Session() as db:
            rule_id = str(db.scalar(text("SELECT id FROM split_rules LIMIT 1")))
        assert client.patch(f"/api/v1/rules/{rule_id}", headers=h, json={"status": "ACTIVE"}).status_code == 403
        assert client.get("/api/v1/wallets", headers=h).status_code == 200                       # viewing/configuring stays open

        payload = {"session_id": "sess_1", "status": "Approved", "vendor_data": str(uid)}
        first = didit(client, payload)
        assert first.status_code == 200 and first.json()["kycStatus"] == "APPROVED"
        again = [didit(client, payload).json()["status"] for _ in range(3)]
        assert again == ["duplicate"] * 3                                                        # replays do nothing
        assert world.dva.accounts == 1                                                           # and cannot make a second account
        with world.Session() as db:
            assert db.scalar(select(func.count()).select_from(Notification).where(Notification.title.like("KYC Verification%"))) == 1
            assert db.get(User, uid).dva_account_number == "9900000001"

        # after approval the gate opens
        assert client.patch(f"/api/v1/rules/{rule_id}", headers=h, json={"status": "ACTIVE"}).status_code == 200
        assert client.post("/api/v1/pay-in/simulate", headers=h, json={"amountKobo": 1_000}).status_code == 200


# ============================================================ auth + email verification
def test_register_verify_email_and_login_on_postgres(world):
    with TestClient(app) as client:
        body = {"fullName": "New Person", "email": "new@example.com", "password": PASSWORD, "confirmPassword": PASSWORD}
        assert client.post("/api/v1/auth/register", json={**body, "confirmPassword": "different-password-1"}).status_code == 422
        assert client.post("/api/v1/auth/register", json=body).status_code in (200, 201)
        (email, code), = world.mail.verification
        assert email == "new@example.com" and len(code) == 6
        # cannot log in (or use the API) until the email is verified
        assert client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD}).status_code == 403
        # a wrong code verifies nothing; the right one works exactly once
        client.post("/api/v1/auth/verify-email", json={"email": email, "code": "000000" if code != "000000" else "111111"})
        assert client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD}).status_code == 403
        assert client.post("/api/v1/auth/verify-email", json={"email": email, "code": code}).status_code == 200
        res = client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD})
        assert res.status_code == 200 and res.json()["accessToken"]
        assert client.post("/api/v1/auth/register", json=body).status_code == 201              # duplicate: same answer, nothing revealed
        with world.Session() as db:
            row = db.scalar(select(EmailVerificationCode))
            assert row.used_at is not None                                                      # one-use
            assert db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "EMAIL_VERIFIED")) == 1
        assert client.post("/api/v1/auth/login", json={"email": email, "password": "wrong-password-123"}).status_code == 401
        assert client.get("/api/v1/bootstrap").status_code == 401                                # no token, no data
        boot = client.get("/api/v1/bootstrap", headers={"Authorization": f"Bearer {res.json()['accessToken']}"})
        assert boot.status_code == 200 and boot.json()["salaryBalanceKobo"] == 0


# ============================================================ the whole product, end to end, over HTTP
def test_end_to_end_register_to_statement(world):
    with TestClient(app) as client:
        reg = {"fullName": "Ada Obi", "email": "ada@example.com", "password": PASSWORD, "confirmPassword": PASSWORD}
        client.post("/api/v1/auth/register", json=reg)
        (_, code), = world.mail.verification
        client.post("/api/v1/auth/verify-email", json={"email": "ada@example.com", "code": code})
        h = login(client, "ada@example.com")
        client.patch("/api/v1/me", headers=h, json={"phone": "08031234567"})
        uid = uuid.UUID(client.get("/api/v1/bootstrap", headers=h).json()["user"]["id"])

        assert didit(client, {"session_id": "e2e_s", "status": "Approved", "vendor_data": str(uid)}).json()["kycStatus"] == "APPROVED"
        boot = client.get("/api/v1/bootstrap", headers=h).json()
        account, code_ = boot["user"]["dvaAccountNumber"], None
        assert boot["user"]["dvaStatus"] == "ACTIVE" and account == "9900000001"
        with world.Session() as db:
            code_ = db.get(User, uid).paystack_customer_code

        wallet = client.post("/api/v1/wallets", headers=h, json={"name": "Rent", "category": "Housing", "color": "blue"}).json()
        ben = client.post("/api/v1/beneficiaries", headers=h, json={
            "name": "Mum", "category": "Family", "bankName": "Zenith", "bankCode": "057", "accountNumber": "0123456789"}).json()
        for body in ({"name": "Rent 20%", "priority": 1, "ruleType": "PERCENT_OF_SALARY", "value": 20, "destinationType": "WALLET", "targetWalletId": wallet["id"], "status": "ACTIVE"},
                     {"name": "Mum 15k", "priority": 2, "ruleType": "FIXED_KOBO", "value": 1_500_000, "destinationType": "BENEFICIARY", "beneficiaryId": ben["id"], "status": "ACTIVE"}):
            assert client.post("/api/v1/rules", headers=h, json=body).status_code == 201

        world.verifier.amounts["sal_e2e"] = 10_000_000
        assert post_charge(client, "sal_e2e", 10_000_000, code_, account).json()["status"] == "processed"       # salary arrives; split runs after the reply
        deadline = time.time() + 20
        while time.time() < deadline and world.kit.count(Transaction, Transaction.kind == "BENEFICIARY_PAYOUT", Transaction.provider_reference.is_not(None)) == 0:
            time.sleep(0.2)
        assert world.transfers.initiated == 1                                                                   # the bank transfer was sent once

        boot = client.get("/api/v1/bootstrap", headers=h).json()
        assert boot["salaryBalanceKobo"] == 10_000_000 - 2_000_000 - 1_500_000
        assert boot["wallets"][0]["balanceKobo"] == 2_000_000
        payout = next(t for t in boot["transactions"] if t["kind"] == "BENEFICIARY_PAYOUT")
        assert payout["status"] == "Pending"
        ref = payout_reference(uuid.UUID(payout["id"]))
        raw = json.dumps({"event": "transfer.success", "data": {"reference": ref}}).encode()
        assert client.post("/api/v1/webhooks/paystack", content=raw, headers={"x-paystack-signature": paystack_signature(raw)}).json()["status"] == "processed"

        history = client.get("/api/v1/allocations/history", headers=h).json()
        assert history["total"] == 1 and history["items"][0]["status"] == "Successful" and history["items"][0]["triggerType"] == "AUTOMATIC"
        receipt = client.get(f"/api/v1/transactions/{payout['id']}/receipt.pdf", headers=h)
        assert receipt.status_code == 200 and receipt.content.startswith(b"%PDF")
        today = datetime.now().date().isoformat()
        rows = list(csv.reader(io.StringIO(client.get(f"/api/v1/statements/export?format=csv&from={today}&to={today}", headers=h).content.decode("utf-8-sig"))))
        opening, closing, totals = float(rows[1][5]), float(rows[-2][5]), rows[-1]
        assert round(opening + float(totals[3]) - float(totals[4]), 2) == closing == 65_000.00                  # the statement reconciles to the ledger
        cash = client.get("/api/v1/analytics/cash-flow", headers=h).json()
        assert cash["totals"]["salaryReceivedKobo"] == 10_000_000 and cash["totals"]["distributedKobo"] == 3_500_000
        assert world.kit.totals()[0] == world.kit.totals()[1]
        assert world.kit.balance_of(salary_service.CLEARING_ACCOUNT_NUMBER) == 0
