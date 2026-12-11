from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db
from app.core.database import Base
from app.core.rate_limit import limiter
from app.core.security import hash_password
from app.main import app
from app.models.audit_log import AuditLog
from app.models.ledger import Account, AccountType
from app.models.payment import Transaction
from app.models.user import User

ADMIN_PASSWORD = "admin-password-123"


@pytest.fixture
def env(monkeypatch):
    import app.core.security as security_module

    settings = SimpleNamespace(jwt_secret_key="test-only-secret-" + "x" * 40, jwt_expiry_minutes=30, otp_expiry_minutes=10)
    monkeypatch.setattr(security_module, "get_settings", lambda: settings)
    engine = create_engine("sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_db
    limiter.reset()
    with TestClient(app) as client:
        yield client, Session
    app.dependency_overrides.pop(get_db, None)
    Base.metadata.drop_all(engine)
    engine.dispose()


def make_user(Session, email, *, role="USER", kyc="NOT_STARTED", account=True, name="Test User") -> uuid.UUID:
    with Session() as db:
        user = User(
            full_name=name, email=email, password_hash=hash_password(ADMIN_PASSWORD),
            is_email_verified=True, role=role, kyc_status=kyc,
            dva_status="ACTIVE" if account else "NOT_REQUESTED", dva_account_number=("90" + uuid.uuid4().hex[:8]) if account else None,
        )
        db.add(user)
        db.flush()
        if account:
            db.add(Account(user_id=user.id, account_type=AccountType.SALARY, account_number="PS" + uuid.uuid4().hex[:18]))
        db.commit()
        return user.id


def login(client, email, path="/api/v1/admin/login"):
    return client.post(path, json={"email": email, "password": ADMIN_PASSWORD})


def admin_headers(client, Session):
    make_user(Session, "admin@example.com", role="ADMIN", account=False, name="Ada Admin")
    token = login(client, "admin@example.com").json()["accessToken"]
    return {"Authorization": f"Bearer {token}"}


def test_admin_login_succeeds_and_is_audited(env):
    client, Session = env
    make_user(Session, "admin@example.com", role="ADMIN")
    res = login(client, "admin@example.com")
    assert res.status_code == 200 and res.json()["accessToken"]
    with Session() as db:
        assert db.scalar(select(AuditLog.id).where(AuditLog.action == "ADMIN_LOGIN")) is not None


def test_customer_cannot_use_admin_login_or_endpoints(env):
    client, Session = env
    make_user(Session, "cust@example.com")
    assert login(client, "cust@example.com").status_code == 401
    # a valid customer token (from the normal login) is rejected by admin endpoints
    token = login(client, "cust@example.com", "/api/v1/auth/login").json()["accessToken"]
    headers = {"Authorization": f"Bearer {token}"}
    for path in ("/api/v1/admin/stats", "/api/v1/admin/users", "/api/v1/admin/transactions", "/api/v1/admin/me"):
        assert client.get(path, headers=headers).status_code == 403
    assert client.get("/api/v1/admin/stats").status_code == 401


def test_admin_login_wrong_password_and_unknown_email_look_the_same(env):
    client, Session = env
    make_user(Session, "admin@example.com", role="ADMIN")
    bad = client.post("/api/v1/admin/login", json={"email": "admin@example.com", "password": "wrong"})
    unknown = client.post("/api/v1/admin/login", json={"email": "nobody@example.com", "password": "wrong"})
    assert bad.status_code == unknown.status_code == 401
    assert bad.json() == unknown.json()


def test_stats_counts_only_customers(env):
    client, Session = env
    headers = admin_headers(client, Session)
    make_user(Session, "a@example.com", kyc="APPROVED")
    make_user(Session, "b@example.com", kyc="APPROVED")
    make_user(Session, "c@example.com", kyc="IN_PROGRESS")
    uid = make_user(Session, "d@example.com", kyc="APPROVED")
    with Session() as db:
        db.add(Transaction(user_id=uid, reference="sal-1", kind="SALARY_INFLOW", status="Success", amount_kobo=500_000, signed_display_kobo=500_000))
        db.add(Transaction(user_id=uid, reference="sal-2", kind="SALARY_INFLOW", status="Pending", amount_kobo=999, signed_display_kobo=999))
        db.add(Transaction(user_id=uid, reference="mv-1", kind="WALLET_TO_SALARY", status="Success", amount_kobo=777, signed_display_kobo=777))
        db.commit()
    body = client.get("/api/v1/admin/stats", headers=headers).json()
    assert body == {"totalUsers": 4, "verifiedUsers": 3, "unverifiedUsers": 1, "totalSalaryPaidKobo": 500_000, "pendingVerificationUsers": 1, "usersPaidCount": 1}


def test_user_list_search_filter_and_eligibility(env):
    client, Session = env
    headers = admin_headers(client, Session)
    make_user(Session, "ready@example.com", kyc="APPROVED", name="Ready Rita")
    make_user(Session, "pending@example.com", kyc="IN_PROGRESS", name="Pending Paul")
    make_user(Session, "noacct@example.com", kyc="APPROVED", account=False, name="Nora NoAccount")
    rows = {r["email"]: r for r in client.get("/api/v1/admin/users", headers=headers).json()["items"]}
    assert "admin@example.com" not in rows
    assert rows["ready@example.com"]["payInEligible"] is True
    assert rows["ready@example.com"]["maskedAccountNumber"].startswith("******")
    assert rows["ready@example.com"]["totalPaidKobo"] == 0
    assert rows["pending@example.com"]["payInIneligibleReason"] == "KYC not approved"
    assert rows["noacct@example.com"]["payInIneligibleReason"] == "Salary account not provisioned"
    found = client.get("/api/v1/admin/users?search=paul", headers=headers).json()
    assert [r["email"] for r in found["items"]] == ["pending@example.com"]
    approved = client.get("/api/v1/admin/users?kyc=APPROVED", headers=headers).json()
    assert approved["total"] == 2
    unverified = client.get("/api/v1/admin/users?verified=false", headers=headers).json()
    assert [r["email"] for r in unverified["items"]] == ["pending@example.com"]


def test_user_detail_and_audit(env):
    client, Session = env
    headers = admin_headers(client, Session)
    uid = make_user(Session, "u@example.com", kyc="APPROVED")
    res = client.get(f"/api/v1/admin/users/{uid}", headers=headers)
    assert res.status_code == 200
    body = res.json()
    assert body["user"]["email"] == "u@example.com"
    assert body["salaryAccount"]["balanceKobo"] == 0
    assert body["wallets"] == [] and body["beneficiaries"] == [] and body["rules"] == []
    assert client.get(f"/api/v1/admin/users/{uuid.uuid4()}", headers=headers).status_code == 404
    with Session() as db:
        assert db.scalar(select(AuditLog.id).where(AuditLog.action == "ADMIN_VIEWED_USER")) is not None


def test_admin_cannot_be_opened_as_a_customer_record(env):
    client, Session = env
    headers = admin_headers(client, Session)
    with Session() as db:
        admin_id = db.scalar(select(User.id).where(User.role == "ADMIN"))
    assert client.get(f"/api/v1/admin/users/{admin_id}", headers=headers).status_code == 404


def test_transactions_list_filters(env):
    client, Session = env
    headers = admin_headers(client, Session)
    a = make_user(Session, "a@example.com", name="Alice A")
    b = make_user(Session, "b@example.com", name="Bob B")
    with Session() as db:
        db.add(Transaction(user_id=a, reference="SAL-AAA", kind="SALARY_INFLOW", status="Success", amount_kobo=100, signed_display_kobo=100))
        db.add(Transaction(user_id=b, reference="SAL-BBB", kind="SALARY_INFLOW", status="Failed", amount_kobo=200, signed_display_kobo=200))
        db.add(Transaction(user_id=a, reference="MOVE-1", kind="WALLET_TO_SALARY", status="Success", amount_kobo=50, signed_display_kobo=50))
        db.commit()
    everything = client.get("/api/v1/admin/transactions", headers=headers).json()
    assert everything["total"] == 2  # salary only, no wallet moves
    assert [i["reference"] for i in client.get("/api/v1/admin/transactions?status=Failed", headers=headers).json()["items"]] == ["SAL-BBB"]
    assert client.get(f"/api/v1/admin/transactions?userId={a}", headers=headers).json()["total"] == 1
    assert client.get("/api/v1/admin/transactions?search=bob", headers=headers).json()["total"] == 1


def test_admin_profile_update_and_password_change(env):
    client, Session = env
    headers = admin_headers(client, Session)
    updated = client.patch("/api/v1/admin/me", headers=headers, json={"firstName": "Grace", "phone": "08012345678"}).json()
    assert updated["firstName"] == "Grace" and updated["lastName"] == "Admin" and updated["phone"] == "+2348012345678"
    bad = client.post("/api/v1/admin/me/change-password", headers=headers, json={"currentPassword": "nope", "newPassword": "a-new-password-123"})
    assert bad.status_code == 400
    ok = client.post("/api/v1/admin/me/change-password", headers=headers, json={"currentPassword": ADMIN_PASSWORD, "newPassword": "a-new-password-123"})
    assert ok.status_code == 200
    assert client.post("/api/v1/admin/login", json={"email": "admin@example.com", "password": "a-new-password-123"}).status_code == 200
    with Session() as db:
        actions = set(db.scalars(select(AuditLog.action)).all())
    assert {"ADMIN_PROFILE_UPDATED", "ADMIN_PASSWORD_CHANGED"} <= actions


def test_user_detail_shows_real_rules_and_split_history_with_per_rule_breakdown(env):
    from app.models.payment import Beneficiary, Wallet
    from app.models.rule import SplitRule
    from app.services import split_service
    from app.services.salary_service import record_salary_inflow

    client, Session = env
    headers = admin_headers(client, Session)
    uid = make_user(Session, "u@example.com", kyc="APPROVED")
    with Session() as db:
        acc = Account(user_id=uid, account_type=AccountType.SAVINGS_WALLET, account_number="PS" + uuid.uuid4().hex[:18])
        db.add(acc)
        db.flush()
        wallet = Wallet(user_id=uid, account_id=acc.id, name="Rent Wallet", category="Rent")
        ben = Beneficiary(user_id=uid, name="Mum", category="Family", bank_name="Zenith", bank_code="057", account_number="0123454857")
        db.add_all([wallet, ben])
        db.flush()
        db.add_all([
            SplitRule(user_id=uid, name="Rent 20%", priority=1, rule_type="PERCENT_OF_SALARY", value=20, destination_type="WALLET", target_wallet_id=wallet.id, status="ACTIVE"),
            SplitRule(user_id=uid, name="Mum 15k", priority=2, rule_type="FIXED_KOBO", value=1_500_000, destination_type="BENEFICIARY", beneficiary_id=ben.id, status="ACTIVE"),
        ])
        db.commit()
        user = db.get(User, uid)
        record_salary_inflow(db, user=user, amount_kobo=10_000_000, ledger_reference="paystack:charge.success:r1", source="PAYSTACK")
        assert split_service.run_split(db, user, trigger="MANUAL", source_reference="manual:t1").status == "executed"

    body = client.get(f"/api/v1/admin/users/{uid}", headers=headers).json()
    assert [(r["name"], r["destinationLabel"], r["status"]) for r in body["rules"]] == [
        ("Rent 20%", "Rent Wallet", "ACTIVE"), ("Mum 15k", "Mum (Zenith)", "ACTIVE")]
    assert {r["name"]: r["allocatedThisMonthKobo"] for r in body["rules"]} == {"Rent 20%": 2_000_000, "Mum 15k": 1_500_000}
    (run,) = body["executions"]
    assert (run["status"], run["triggerType"], run["salaryAmountKobo"], run["remainingKobo"]) == ("Pending", "MANUAL", 10_000_000, 6_500_000)
    assert [(i["ruleName"], i["destinationLabel"], i["actualKobo"], i["status"]) for i in run["items"]] == [
        ("Rent 20%", "Rent Wallet", 2_000_000, "Success"), ("Mum 15k", "Mum (Zenith)", 1_500_000, "Pending")]
    assert "0123454857" not in str(body)                         # beneficiary account stays masked everywhere

    with Session() as db:                                        # deleting the rule and the wallet must not rewrite history
        rule = db.scalar(select(SplitRule).where(SplitRule.name == "Rent 20%"))
        db.delete(rule)
        db.commit()
    after = client.get(f"/api/v1/admin/users/{uid}", headers=headers).json()
    assert [r["name"] for r in after["rules"]] == ["Mum 15k"]
    assert [i["ruleName"] for i in after["executions"][0]["items"]] == ["Rent 20%", "Mum 15k"]   # snapshot intact
