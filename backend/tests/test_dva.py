from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db, get_verified_user
from app.core.database import Base
from app.core.rate_limit import limiter
from app.main import app
from app.models.audit_log import AuditLog
from app.models.user import Notification, User
from app.providers.paystack import (
    DedicatedAccount,
    DedicatedAccountError,
    PaystackProvider,
    ProviderError,
    get_dva_provider,
)
from app.services import dva_service

PAYSTACK_SECRET = "sk_test_unit_secret"
DIDIT_SECRET = "didit_unit_secret"


class FakeDva:
    def __init__(self):
        self.customers = 0
        self.accounts = 0
        self.mode = "ok"
        self.counter = 0

    def create_customer(self, email, first_name, last_name, phone):
        self.customers += 1
        if self.mode == "down":
            raise ProviderError("Paystack is temporarily unavailable")
        return f"CUS_{first_name}_{self.customers}"

    def create_dedicated_account(self, customer_code, preferred_bank):
        self.accounts += 1
        if self.mode == "down":
            raise ProviderError("Paystack is temporarily unavailable")
        if self.mode == "reject":
            raise DedicatedAccountError("Customer is not eligible")
        self.counter += 1
        return DedicatedAccount(account_number=f"99000000{self.counter:02d}", account_name="PAYSPLIT/TEST", bank_name="Wema Bank")


class FakeEmail:
    async def send_kyc_status_email(self, *a, **k):
        return None


@pytest.fixture
def env(monkeypatch):
    import app.api.v1.webhooks as webhooks_module

    settings = SimpleNamespace(
        paystack_secret_key=PAYSTACK_SECRET, dva_preferred_bank="test-bank", didit_webhook_secret=DIDIT_SECRET
    )
    monkeypatch.setattr(webhooks_module, "get_settings", lambda: settings)
    monkeypatch.setattr(dva_service, "get_settings", lambda: settings)
    monkeypatch.setattr(webhooks_module, "email_provider", FakeEmail())
    fake = FakeDva()
    monkeypatch.setattr(webhooks_module, "get_dva_provider", lambda: fake)

    engine = create_engine("sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    current = {"id": None}

    def make_user(email, kyc="APPROVED", phone="08012345678", name="Ada Obi"):
        with Session() as db:
            u = User(full_name=name, email=email, password_hash="x", is_email_verified=True, kyc_status=kyc, phone=phone)
            db.add(u)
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
    app.dependency_overrides[get_dva_provider] = lambda: fake
    limiter.reset()
    with TestClient(app) as client:
        yield client, Session, make_user, current, fake
    for dep in (get_db, get_verified_user, get_dva_provider):
        app.dependency_overrides.pop(dep, None)
    Base.metadata.drop_all(engine)
    engine.dispose()


def user_row(Session, uid):
    with Session() as db:
        return db.get(User, uid)


# ------------------------------------------------------------------ service
def test_provision_stores_everything_and_is_idempotent(env):
    _, Session, make_user, _, fake = env
    uid = make_user("a@example.com")
    with Session() as db:
        assert dva_service.provision_dva_for_user(db, db.get(User, uid), fake).status == dva_service.ACTIVE
    u = user_row(Session, uid)
    assert u.dva_account_number == "9900000001" and u.dva_bank_name == "Wema Bank"
    assert u.dva_status == "ACTIVE" and u.paystack_customer_code.startswith("CUS_Ada")
    with Session() as db:
        assert dva_service.provision_dva_for_user(db, db.get(User, uid), fake).status == dva_service.ALREADY
        assert db.scalar(select(Notification.id).where(Notification.user_id == uid)) is not None
        audit = db.scalar(select(AuditLog).where(AuditLog.action == "DVA_PROVISIONED"))
        assert "9900000001" not in str(audit.metadata_json)  # account number is not written to the audit log
    assert (fake.customers, fake.accounts) == (1, 1)  # the second call did not touch Paystack


def test_nothing_is_called_when_kyc_or_profile_is_incomplete(env):
    _, Session, make_user, _, fake = env
    ids = {
        "kyc": make_user("k@example.com", kyc="IN_PROGRESS"),
        "phone": make_user("p@example.com", phone=""),
        "name": make_user("n@example.com", name="Mononym"),
    }
    results = {}
    for key, uid in ids.items():
        with Session() as db:
            results[key] = dva_service.provision_dva_for_user(db, db.get(User, uid), fake)
    assert results["kyc"].status == dva_service.NOT_ELIGIBLE
    assert results["phone"].status == dva_service.MISSING and results["phone"].missing == ["phone number"]
    assert results["name"].status == dva_service.MISSING and "first and last name" in results["name"].missing
    assert (fake.customers, fake.accounts) == (0, 0)
    assert all(user_row(Session, uid).dva_account_number is None for uid in ids.values())


def test_provider_failure_is_recorded_and_retry_reuses_the_customer(env):
    _, Session, make_user, _, fake = env
    uid = make_user("a@example.com")
    fake.mode = "reject"
    with Session() as db:
        res = dva_service.provision_dva_for_user(db, db.get(User, uid), fake)
    assert res.status == dva_service.FAILED
    u = user_row(Session, uid)
    assert u.dva_status == "FAILED" and u.dva_account_number is None and u.paystack_customer_code is not None
    code, customers_before = u.paystack_customer_code, fake.customers
    fake.mode = "ok"
    with Session() as db:
        assert dva_service.provision_dva_for_user(db, db.get(User, uid), fake).status == dva_service.ACTIVE
    u = user_row(Session, uid)
    assert u.dva_status == "ACTIVE" and u.paystack_customer_code == code and fake.customers == customers_before
    with Session() as db:
        assert db.scalar(select(AuditLog.id).where(AuditLog.action == "DVA_PROVISION_FAILED")) is not None


def test_database_refuses_one_number_for_two_users(env):
    _, Session, make_user, _, _ = env
    a, b = make_user("a@example.com"), make_user("b@example.com")
    with Session() as db:
        db.get(User, a).dva_account_number = "1234567890"
        db.commit()
    with Session() as db:
        db.get(User, b).dva_account_number = "1234567890"
        with pytest.raises(IntegrityError):
            db.commit()


# ------------------------------------------------------------------ endpoint
def test_my_dva_endpoint_status_codes(env):
    client, Session, make_user, current, fake = env
    current["id"] = make_user("k@example.com", kyc="IN_PROGRESS")
    assert client.post("/api/v1/me/dva").status_code == 409
    current["id"] = make_user("p@example.com", phone="")
    res = client.post("/api/v1/me/dva")
    assert res.status_code == 422 and "phone" in res.json()["detail"]
    current["id"] = make_user("ok@example.com")
    fake.mode = "down"
    assert client.post("/api/v1/me/dva").status_code == 503
    fake.mode = "ok"
    ok = client.post("/api/v1/me/dva")
    assert ok.status_code == 200 and ok.json()["accountNumber"] == "9900000001" and ok.json()["dvaStatus"] == "ACTIVE"
    again = client.post("/api/v1/me/dva")
    assert again.json()["status"] == "ALREADY" and again.json()["accountNumber"] == "9900000001"


# ------------------------------------------------------------------ webhooks
def paystack_post(client, body: dict, secret: str = PAYSTACK_SECRET, signature: str | None = None):
    raw = json.dumps(body).encode()
    sig = signature if signature is not None else hmac.new(secret.encode(), raw, hashlib.sha512).hexdigest()
    return client.post("/api/v1/webhooks/paystack", content=raw, headers={"x-paystack-signature": sig, "content-type": "application/json"})


def test_paystack_webhook_authenticates_with_the_settings_secret(env):
    client, *_ = env
    body = {"event": "transfer.success", "data": {}}
    assert paystack_post(client, body).status_code == 200                     # was always 401 before the fix
    assert paystack_post(client, body, secret="sk_test_wrong").status_code == 401
    assert paystack_post(client, body, signature="").status_code == 401
    assert client.post("/api/v1/webhooks/paystack", json=body).status_code == 401  # no header at all


def test_paystack_webhook_rejects_everything_when_no_secret_is_configured(env, monkeypatch):
    import app.api.v1.webhooks as webhooks_module

    client, *_ = env
    monkeypatch.setattr(webhooks_module, "get_settings", lambda: SimpleNamespace(paystack_secret_key=""))
    assert paystack_post(client, {"event": "x"}, secret="").status_code == 401


def test_assign_success_webhook_stores_the_number_once(env):
    client, Session, make_user, _, _ = env
    uid = make_user("a@example.com")
    with Session() as db:
        db.get(User, uid).paystack_customer_code = "CUS_abc"
        db.commit()
    event = {"event": "dedicatedaccount.assign.success", "data": {
        "customer": {"customer_code": "CUS_abc", "email": "a@example.com"},
        "dedicated_account": {"account_number": "8800000001", "account_name": "ADA OBI", "bank": {"name": "Wema Bank"}}}}
    assert paystack_post(client, event).json()["status"] == "processed"
    u = user_row(Session, uid)
    assert (u.dva_account_number, u.dva_status, u.dva_bank_name) == ("8800000001", "ACTIVE", "Wema Bank")
    event["data"]["dedicated_account"]["account_number"] = "8800000099"
    assert paystack_post(client, event).json()["status"] == "duplicate"        # redelivery cannot overwrite
    assert user_row(Session, uid).dva_account_number == "8800000001"
    unknown = {"event": "dedicatedaccount.assign.success", "data": {"customer": {"customer_code": "CUS_nobody"}}}
    assert paystack_post(client, unknown).json()["status"] == "ignored"


def didit_post(client, payload: dict):
    ts = str(int(time.time()))
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    sig = hmac.new(DIDIT_SECRET.encode(), canonical, hashlib.sha256).hexdigest()
    return client.post("/api/v1/webhooks/didit", json=payload, headers={"X-Signature-V2": sig, "X-Timestamp": ts})


def test_didit_approval_provisions_a_dva_and_a_paystack_outage_never_fails_the_webhook(env):
    client, Session, make_user, _, fake = env
    good = make_user("good@example.com", kyc="IN_PROGRESS")
    res = didit_post(client, {"session_id": "s1", "status": "Approved", "vendor_data": str(good)})
    assert res.status_code == 200 and res.json()["kycStatus"] == "APPROVED"
    assert user_row(Session, good).dva_account_number is not None

    fake.mode = "down"
    flaky = make_user("flaky@example.com", kyc="IN_PROGRESS")
    res = didit_post(client, {"session_id": "s2", "status": "Approved", "vendor_data": str(flaky)})
    assert res.status_code == 200 and res.json()["kycStatus"] == "APPROVED"      # Didit is not told to retry
    u = user_row(Session, flaky)
    assert u.kyc_status == "APPROVED" and u.dva_account_number is None and u.dva_status == "FAILED"

    declined = make_user("no@example.com", kyc="IN_PROGRESS")
    calls = fake.accounts
    didit_post(client, {"session_id": "s3", "status": "Declined", "vendor_data": str(declined)})
    assert fake.accounts == calls                                                 # only approvals provision


# ------------------------------------------------------------------ Paystack adapter (HTTP mocked)
def test_paystack_adapter_maps_responses_without_leaking_the_secret(monkeypatch):
    def respond(route):
        status, payload = route
        monkeypatch.setattr(
            httpx, "request", lambda method, url, **kw: httpx.Response(status, json=payload, request=httpx.Request(method, url))
        )

    p = PaystackProvider(secret_key="sk_test_unit_secret")
    respond((200, {"data": {"customer_code": "CUS_1"}}))
    assert p.create_customer("a@example.com", "Ada", "Obi", "0801") == "CUS_1"
    respond((200, {"data": {"account_number": "123", "account_name": "ADA", "bank": {"name": "Wema Bank"}}}))
    assert p.create_dedicated_account("CUS_1", "wema-bank") == DedicatedAccount("123", "ADA", "Wema Bank")
    respond((400, {"message": "Customer not eligible"}))
    with pytest.raises(DedicatedAccountError, match="not eligible"):
        p.create_dedicated_account("CUS_1", "wema-bank")
    respond((403, {"message": "Dedicated NUBAN is not available for your business"}))
    with pytest.raises(ProviderError):
        p.create_dedicated_account("CUS_1", "wema-bank")
    respond((503, {}))
    with pytest.raises(ProviderError):
        p.create_dedicated_account("CUS_1", "wema-bank")
    respond((200, {"data": {"account_number": "", "account_name": ""}}))
    with pytest.raises(ProviderError):
        p.create_dedicated_account("CUS_1", "wema-bank")

    def boom(method, url, **kw):
        raise httpx.ConnectError("sk_test_unit_secret in message?", request=httpx.Request(method, url))

    monkeypatch.setattr(httpx, "request", boom)
    with pytest.raises(ProviderError) as exc:
        p.create_dedicated_account("CUS_1", "wema-bank")
    assert "sk_test_unit_secret" not in str(exc.value)
    with pytest.raises(ProviderError):
        PaystackProvider(secret_key=" ").create_customer("a@example.com", "A", "B", "1")


def test_customer_that_already_exists_is_looked_up_by_email(monkeypatch):
    seen = []

    def fake(method, url, **kw):
        seen.append((method, url.rsplit("/", 1)[-1]))
        if method == "POST":
            return httpx.Response(400, json={"message": "Customer already exists"}, request=httpx.Request(method, url))
        return httpx.Response(200, json={"data": {"customer_code": "CUS_existing"}}, request=httpx.Request(method, url))

    monkeypatch.setattr(httpx, "request", fake)
    assert PaystackProvider(secret_key="sk_test_x").create_customer("a@example.com", "A", "B", "1") == "CUS_existing"
    assert seen == [("POST", "customer"), ("GET", "a@example.com")]


def test_preferred_bank_is_test_bank_for_test_keys_unless_overridden():
    from app.core.config import Settings

    assert Settings(paystack_secret_key="sk_test_x", paystack_dva_bank="").dva_preferred_bank == "test-bank"
    assert Settings(paystack_secret_key="sk_live_x", paystack_dva_bank="").dva_preferred_bank == "wema-bank"
    assert Settings(paystack_secret_key="sk_test_x", paystack_dva_bank="titan-paystack").dva_preferred_bank == "titan-paystack"
