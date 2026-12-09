from __future__ import annotations

import uuid

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db, get_verified_user
from app.core.database import Base
from app.core.rate_limit import limiter
from app.main import app
from app.models.audit_log import AuditLog
from app.models.payment import Beneficiary, Transaction
from app.models.user import User
from app.providers.paystack import AccountLookupError, Bank, PaystackProvider, ProviderError, get_bank_directory


class FakeDirectory:
    def __init__(self):
        self.calls = 0
        self.mode = "ok"

    def list_banks(self):
        if self.mode == "down":
            raise ProviderError("Bank lookup is temporarily unavailable")
        return [Bank("Zenith Bank PLC", "057"), Bank("GTBank", "058")]

    def resolve_account(self, account_number, bank_code):
        self.calls += 1
        if self.mode == "down":
            raise ProviderError("Account lookup is temporarily unavailable")
        if self.mode == "bad":
            raise AccountLookupError("We couldn't verify that account. Check the bank and account number.")
        return f"RESOLVED {account_number[-4:]}"


@pytest.fixture
def env():
    engine = create_engine("sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    current = {"id": None}
    directory = FakeDirectory()

    def make_user(email, kyc="NOT_STARTED"):
        with Session() as db:
            u = User(full_name="T U", email=email, password_hash="x", is_email_verified=True, kyc_status=kyc)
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
    app.dependency_overrides[get_bank_directory] = lambda: directory
    limiter.reset()
    with TestClient(app) as client:
        yield client, Session, make_user, current, directory
    for dep in (get_db, get_verified_user, get_bank_directory):
        app.dependency_overrides.pop(dep, None)
    Base.metadata.drop_all(engine)
    engine.dispose()


BODY = {"name": "Funke Adebayo", "category": "Family", "bankName": "Zenith Bank PLC", "bankCode": "057", "accountNumber": "0123454857"}


def test_create_masks_account_resolves_name_and_needs_no_kyc(env):
    client, Session, make_user, current, directory = env
    current["id"] = make_user("a@example.com", kyc="NOT_STARTED")
    res = client.post("/api/v1/beneficiaries", json=BODY)
    assert res.status_code == 201
    body = res.json()
    assert body["accountNumber"] == "******4857"
    assert "0123454857" not in res.text
    assert body["accountName"] == "RESOLVED 4857" and body["status"] == "ACTIVE"
    assert [b["id"] for b in client.get("/api/v1/beneficiaries").json()] == [body["id"]]
    assert client.get(f"/api/v1/beneficiaries/{body['id']}").json()["accountNumber"] == "******4857"
    with Session() as db:
        assert db.scalar(select(AuditLog.id).where(AuditLog.action == "BENEFICIARY_CREATED")) is not None


def test_validation(env):
    client, _, make_user, current, _ = env
    current["id"] = make_user("a@example.com")
    for bad in ({"accountNumber": "12345"}, {"accountNumber": "12345678ab"}, {"name": "   "}, {"bankCode": ""}, {"extra": 1}):
        assert client.post("/api/v1/beneficiaries", json={**BODY, **bad}).status_code == 422
    missing = {k: v for k, v in BODY.items() if k != "category"}
    assert client.post("/api/v1/beneficiaries", json=missing).status_code == 422


def test_duplicate_is_409_and_does_not_call_provider(env):
    client, _, make_user, current, directory = env
    current["id"] = make_user("a@example.com")
    assert client.post("/api/v1/beneficiaries", json=BODY).status_code == 201
    before = directory.calls
    assert client.post("/api/v1/beneficiaries", json=BODY).status_code == 409
    assert directory.calls == before


def test_lookup_failure_is_422_and_outage_is_503_and_nothing_saved(env):
    client, Session, make_user, current, directory = env
    current["id"] = make_user("a@example.com")
    directory.mode = "bad"
    assert client.post("/api/v1/beneficiaries", json=BODY).status_code == 422
    directory.mode = "down"
    assert client.post("/api/v1/beneficiaries", json=BODY).status_code == 503
    with Session() as db:
        assert db.scalar(select(Beneficiary.id)) is None


def test_patch_metadata_does_not_relookup_but_bank_change_does(env):
    client, Session, make_user, current, directory = env
    current["id"] = make_user("a@example.com")
    bid = client.post("/api/v1/beneficiaries", json=BODY).json()["id"]
    calls = directory.calls
    res = client.patch(f"/api/v1/beneficiaries/{bid}", json={"category": "Rent", "status": "PAUSED", "narration": "June rent"})
    assert res.status_code == 200 and res.json()["status"] == "PAUSED" and directory.calls == calls
    assert [b["id"] for b in client.get("/api/v1/beneficiaries?status=ACTIVE").json()] == []
    changed = client.patch(f"/api/v1/beneficiaries/{bid}", json={"accountNumber": "0999991111"})
    assert changed.status_code == 200 and changed.json()["accountName"] == "RESOLVED 1111" and directory.calls == calls + 1
    directory.mode = "bad"
    assert client.patch(f"/api/v1/beneficiaries/{bid}", json={"accountNumber": "0888882222"}).status_code == 422
    assert client.get(f"/api/v1/beneficiaries/{bid}").json()["accountNumber"] == "******1111"  # unchanged
    assert client.patch(f"/api/v1/beneficiaries/{bid}", json={"name": None}).status_code == 422
    with Session() as db:
        assert db.scalar(select(Beneficiary.paystack_recipient_code)) is None


def test_patch_to_an_existing_account_is_409(env):
    client, _, make_user, current, _ = env
    current["id"] = make_user("a@example.com")
    client.post("/api/v1/beneficiaries", json=BODY)
    other = client.post("/api/v1/beneficiaries", json={**BODY, "accountNumber": "0777776666"}).json()["id"]
    assert client.patch(f"/api/v1/beneficiaries/{other}", json={"accountNumber": "0123454857"}).status_code == 409


def test_delete_keeps_transactions_and_is_audited(env):
    client, Session, make_user, current, _ = env
    uid = make_user("a@example.com")
    current["id"] = uid
    bid = client.post("/api/v1/beneficiaries", json=BODY).json()["id"]
    with Session() as db:
        db.add(Transaction(user_id=uid, reference="pay-1", kind="BENEFICIARY_PAYOUT", destination_label="Funke Adebayo",
                           beneficiary_id=uuid.UUID(bid), status="Success", amount_kobo=5000, signed_display_kobo=-5000))
        db.commit()
    assert client.delete(f"/api/v1/beneficiaries/{bid}").status_code == 204
    assert client.get("/api/v1/beneficiaries").json() == []
    with Session() as db:
        txn = db.scalar(select(Transaction))
        assert txn is not None and txn.destination_label == "Funke Adebayo"
        assert db.scalar(select(AuditLog.id).where(AuditLog.action == "BENEFICIARY_DELETED")) is not None


def test_other_users_beneficiary_is_404(env):
    client, _, make_user, current, _ = env
    owner, intruder = make_user("o@example.com"), make_user("i@example.com")
    current["id"] = owner
    bid = client.post("/api/v1/beneficiaries", json=BODY).json()["id"]
    current["id"] = intruder
    assert client.get("/api/v1/beneficiaries").json() == []
    assert client.get(f"/api/v1/beneficiaries/{bid}").status_code == 404
    assert client.patch(f"/api/v1/beneficiaries/{bid}", json={"name": "x"}).status_code == 404
    assert client.delete(f"/api/v1/beneficiaries/{bid}").status_code == 404
    # the same bank account is a separate record for each user
    assert client.post("/api/v1/beneficiaries", json=BODY).status_code == 201


def test_banks_and_resolve_endpoints(env):
    client, _, make_user, current, directory = env
    current["id"] = make_user("a@example.com")
    assert client.get("/api/v1/banks").json() == [{"name": "Zenith Bank PLC", "code": "057"}, {"name": "GTBank", "code": "058"}]
    assert client.get("/api/v1/banks/resolve?accountNumber=0123454857&bankCode=057").json() == {"accountName": "RESOLVED 4857"}
    assert client.get("/api/v1/banks/resolve?accountNumber=123&bankCode=057").status_code == 422
    directory.mode = "down"
    assert client.get("/api/v1/banks").status_code == 503


# ---- Paystack adapter (HTTP mocked; no network) ----
def test_paystack_provider_parses_and_maps_errors(monkeypatch):
    def respond(status, payload):
        monkeypatch.setattr(httpx, "get", lambda url, **kw: httpx.Response(status, json=payload, request=httpx.Request("GET", url)))

    p = PaystackProvider(secret_key="sk_test_x")
    respond(200, {"data": [{"name": "B", "code": "2", "active": True}, {"name": "A", "code": "1"}, {"name": "X", "code": "9", "active": False}]})
    assert [b.code for b in p.list_banks()] == ["001", "1", "2"]  # test mode adds Paystack's test bank
    assert [b.code for b in PaystackProvider(secret_key="sk_live_x").list_banks()] == ["1", "2"]  # never in live mode
    respond(200, {"data": {"account_name": " ADA OBI "}})
    assert p.resolve_account("0123456789", "057") == "ADA OBI"
    respond(422, {"message": "Could not resolve account name"})
    with pytest.raises(AccountLookupError):
        p.resolve_account("0123456789", "057")
    respond(503, {})
    with pytest.raises(ProviderError):
        p.resolve_account("0123456789", "057")
    respond(200, {"unexpected": True})
    with pytest.raises(ProviderError):
        p.resolve_account("0123456789", "057")

    def boom(url, **kw):
        raise httpx.ConnectError("secret sk_test_x leaked?", request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx, "get", boom)
    with pytest.raises(ProviderError) as exc:
        p.list_banks()
    assert "sk_test_x" not in str(exc.value)
    with pytest.raises(ProviderError):
        PaystackProvider(secret_key="  ").list_banks()
