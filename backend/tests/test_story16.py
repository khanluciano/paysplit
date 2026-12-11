"""Password reset, security alerts, data export, account closure, admin pay-ins, reconciliation, transfer limit."""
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
from app.core.security import hash_password, verify_password
from app.main import app
from app.models.audit_log import AuditLog
from app.models.ledger import Account, AccountType, JournalEntry, LedgerLine
from app.models.payment import AdminPayIn, Beneficiary, Transaction, Wallet
from app.models.rule import SplitRule
from app.models.user import Notification, PasswordResetCode, User
from app.core.phone import normalize_phone
from app.services import account_security, salary_service, split_service

PASSWORD = "correct-horse-battery"
NEW_PASSWORD = "brand-new-password-1"


@pytest.fixture
def env(monkeypatch):
    import app.core.security as security_module

    settings = SimpleNamespace(jwt_secret_key="test-only-secret-" + "x" * 40, jwt_expiry_minutes=30, otp_expiry_minutes=10)
    monkeypatch.setattr(security_module, "get_settings", lambda: settings)
    sent = []

    class Mail:
        async def send_password_reset_code(self, email, code, minutes=10): sent.append(("reset", email, code))
        async def send_security_alert(self, email, title, detail): sent.append(("alert", email, title))
        async def send_split_summary_email(self, *a, **k): ...
        async def send_salary_received_email(self, *a, **k): ...

    for module in (account_security, split_service, salary_service):
        monkeypatch.setattr(module, "email_provider", Mail())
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
        yield SimpleNamespace(client=client, Session=Session, sent=sent)
    app.dependency_overrides.pop(get_db, None)
    Base.metadata.drop_all(engine)
    engine.dispose()


def make_user(Session, email, *, role="USER", kyc="APPROVED", salary=True, phone="") -> uuid.UUID:
    with Session() as db:
        u = User(full_name="Ada Obi", email=email, password_hash=hash_password(PASSWORD), is_email_verified=True,
                 role=role, kyc_status=kyc, phone=phone,
                 dva_status="ACTIVE" if salary else "NOT_REQUESTED", dva_account_number=("90" + uuid.uuid4().hex[:8]) if salary else None)
        db.add(u)
        db.flush()
        if salary:
            db.add(Account(user_id=u.id, account_type=AccountType.SALARY, account_number="PS" + uuid.uuid4().hex[:18]))
        db.commit()
        return u.id


def add_wallet_rule(Session, uid, *, value=50, rule_type="PERCENT_OF_SALARY", status="ACTIVE"):
    with Session() as db:
        acc = Account(user_id=uid, account_type=AccountType.SAVINGS_WALLET, account_number="PS" + uuid.uuid4().hex[:18])
        db.add(acc)
        db.flush()
        w = Wallet(user_id=uid, account_id=acc.id, name="Rent", category="Rent")
        db.add(w)
        db.flush()
        db.add(SplitRule(user_id=uid, name="Rent rule", priority=1, rule_type=rule_type, value=value,
                         destination_type="WALLET", target_wallet_id=w.id, status=status))
        db.commit()


def user_headers(env, email):
    token = env.client.post("/api/v1/auth/login", json={"email": email, "password": PASSWORD}).json()["accessToken"]
    return {"Authorization": f"Bearer {token}"}


def admin_headers(env, email="admin@example.com"):
    make_user(env.Session, email, role="ADMIN", salary=False)
    token = env.client.post("/api/v1/admin/login", json={"email": email, "password": PASSWORD}).json()["accessToken"]
    return {"Authorization": f"Bearer {token}"}


# ------------------------------------------------------------------ phone
def test_phone_validation_by_country():
    assert normalize_phone("NG", "0803 123 4567") == "+2348031234567"
    assert normalize_phone("NG", "+234 803 123 4567") == "+2348031234567"
    assert normalize_phone("US", "+1 415 555 0123") == "+14155550123"
    for country, bad in (("NG", "12345"), ("NG", "0603123456"), ("NG", "abc"), ("US", "4155550123")):
        with pytest.raises(ValueError):
            normalize_phone(country, bad)


def test_profile_rejects_bad_phone_and_stores_normalised(env):
    make_user(env.Session, "a@example.com")
    h = user_headers(env, "a@example.com")
    assert env.client.patch("/api/v1/me", headers=h, json={"phone": "12345"}).status_code == 422
    ok = env.client.patch("/api/v1/me", headers=h, json={"phone": "08031234567"})
    assert ok.status_code == 200 and ok.json()["phone"] == "+2348031234567"


# ------------------------------------------------------------------ password reset
def test_forgot_password_is_generic_and_only_sends_for_real_accounts(env):
    make_user(env.Session, "a@example.com")
    real = env.client.post("/api/v1/auth/forgot-password", json={"email": "a@example.com"})
    fake = env.client.post("/api/v1/auth/forgot-password", json={"email": "nobody@example.com"})
    assert real.status_code == fake.status_code == 200 and real.json() == fake.json()
    assert [m[1] for m in env.sent if m[0] == "reset"] == ["a@example.com"]


def reset_code(env, email="a@example.com") -> str:
    env.client.post("/api/v1/auth/forgot-password", json={"email": email})
    return [m[2] for m in env.sent if m[0] == "reset" and m[1] == email][-1]


def reset(env, code, email="a@example.com", pw=NEW_PASSWORD, path="/api/v1/auth/reset-password"):
    return env.client.post(path, json={"email": email, "code": code, "newPassword": pw, "confirmPassword": pw})


def test_reset_password_happy_path_is_single_use(env):
    uid = make_user(env.Session, "a@example.com")
    code = reset_code(env)
    assert reset(env, code).status_code == 200
    with env.Session() as db:
        assert verify_password(NEW_PASSWORD, db.get(User, uid).password_hash)
        assert db.scalar(select(AuditLog.id).where(AuditLog.action == "PASSWORD_RESET")) is not None
    assert reset(env, code, pw="another-password-22").status_code == 400  # a code works once
    assert env.client.post("/api/v1/auth/login", json={"email": "a@example.com", "password": NEW_PASSWORD}).status_code == 200


def test_reset_password_wrong_code_burns_after_five_attempts(env):
    make_user(env.Session, "a@example.com")
    good = reset_code(env)
    wrong = "000000" if good != "000000" else "111111"
    for _ in range(5):
        assert reset(env, wrong).status_code == 400
    assert reset(env, good).status_code == 400  # even the right code is now dead


def test_new_code_invalidates_the_old_one_and_expired_codes_fail(env):
    make_user(env.Session, "a@example.com")
    first = reset_code(env)
    second = reset_code(env)
    if first != second:
        assert reset(env, first).status_code == 400
    with env.Session() as db:
        for row in db.scalars(select(PasswordResetCode)):
            row.expires_at = row.expires_at.replace(year=2020)
        db.commit()
    assert reset(env, second).status_code == 400


def test_password_must_match_and_be_strong(env):
    make_user(env.Session, "a@example.com")
    code = reset_code(env)
    bad = env.client.post("/api/v1/auth/reset-password", json={"email": "a@example.com", "code": code, "newPassword": NEW_PASSWORD, "confirmPassword": "different-password-9"})
    assert bad.status_code == 422
    assert reset(env, code, pw="short").status_code == 422


def test_customer_and_admin_resets_are_separate(env):
    make_user(env.Session, "cust@example.com")
    make_user(env.Session, "admin@example.com", role="ADMIN", salary=False)
    # the customer flow never resets an admin, and the admin flow never resets a customer
    env.client.post("/api/v1/auth/forgot-password", json={"email": "admin@example.com"})
    env.client.post("/api/v1/admin/forgot-password", json={"email": "cust@example.com"})
    assert env.sent == []
    env.client.post("/api/v1/admin/forgot-password", json={"email": "admin@example.com"})
    code = env.sent[-1][2]
    assert reset(env, code, email="admin@example.com", path="/api/v1/admin/reset-password").status_code == 200
    ok = env.client.post("/api/v1/admin/login", json={"email": "admin@example.com", "password": NEW_PASSWORD})
    assert ok.status_code == 200


# ------------------------------------------------------------------ security alerts
def test_new_network_login_raises_alert_but_first_login_does_not(env):
    uid = make_user(env.Session, "a@example.com")
    user_headers(env, "a@example.com")  # first login from testclient
    with env.Session() as db:
        assert db.scalar(select(Notification.id).where(Notification.title == "New sign-in")) is None
        for log in db.scalars(select(AuditLog).where(AuditLog.action == "LOGIN")):
            log.ip_address = "203.0.113.9"  # pretend every earlier login came from somewhere else
        db.commit()
    user_headers(env, "a@example.com")
    with env.Session() as db:
        assert db.scalar(select(Notification.id).where(Notification.user_id == uid, Notification.title == "New sign-in")) is not None
    assert any(m[0] == "alert" for m in env.sent)


# ------------------------------------------------------------------ export and closure
def test_export_contains_own_data_and_no_secrets(env):
    uid = make_user(env.Session, "a@example.com")
    other = make_user(env.Session, "b@example.com")
    add_wallet_rule(env.Session, uid)
    add_wallet_rule(env.Session, other)
    res = env.client.get("/api/v1/me/export", headers=user_headers(env, "a@example.com"))
    assert res.status_code == 200 and "attachment" in res.headers["content-disposition"]
    body = res.json()
    assert body["profile"]["email"] == "a@example.com" and len(body["wallets"]) == 1 and len(body["rules"]) == 1
    text = res.text
    assert "password" not in text.lower() and "b@example.com" not in text


def test_close_account_requires_password_and_empty_balances(env):
    uid = make_user(env.Session, "a@example.com")
    add_wallet_rule(env.Session, uid)
    h = user_headers(env, "a@example.com")
    assert env.client.post("/api/v1/me/close", headers=h, json={"password": "wrong"}).status_code == 400
    with env.Session() as db:
        salary_service.record_salary_inflow(db, user=db.get(User, uid), amount_kobo=100_00, ledger_reference="t1", source="SANDBOX")
    blocked = env.client.post("/api/v1/me/close", headers=h, json={"password": PASSWORD})
    assert blocked.status_code == 409 and "salary account" in blocked.json()["detail"]


def test_closed_account_cannot_log_in_or_use_old_token_and_rules_pause(env):
    uid = make_user(env.Session, "a@example.com")
    add_wallet_rule(env.Session, uid)
    h = user_headers(env, "a@example.com")
    assert env.client.post("/api/v1/me/close", headers=h, json={"password": PASSWORD}).status_code == 200
    assert env.client.get("/api/v1/bootstrap", headers=h).status_code == 401
    assert env.client.post("/api/v1/auth/login", json={"email": "a@example.com", "password": PASSWORD}).status_code == 401
    with env.Session() as db:
        assert db.scalar(select(SplitRule.status)) == "PAUSED"
        assert db.get(User, uid) is not None  # records are retained


# ------------------------------------------------------------------ admin pay-ins
def test_admin_pay_in_credits_splits_and_records_the_run(env):
    uid = make_user(env.Session, "a@example.com")
    add_wallet_rule(env.Session, uid, value=30)
    h = admin_headers(env)
    preview = env.client.get(f"/api/v1/admin/pay-ins/preview/{uid}", headers=h).json()
    assert preview["eligible"] and len(preview["rules"]) == 1
    res = env.client.post("/api/v1/admin/pay-ins", headers={**h, "Idempotency-Key": "k1"}, json={"userId": str(uid), "amountKobo": 100_000})
    assert res.status_code == 200, res.text
    run = res.json()
    assert run["status"] == "CONFIRMED" and run["environment"] == "SANDBOX" and run["splitResult"] == "Successful"
    assert run["execution"]["items"][0]["actualKobo"] == 30_000 and run["execution"]["remainingKobo"] == 70_000
    with env.Session() as db:
        txn = db.scalar(select(Transaction).where(Transaction.kind == "SALARY_INFLOW"))
        assert txn.note.startswith("Sandbox simulation")  # never passes for a live receipt
        assert db.scalar(select(AuditLog.id).where(AuditLog.action == "ADMIN_PAY_IN")) is not None
    listed = env.client.get("/api/v1/admin/pay-ins", headers=h).json()
    assert listed["total"] == 1 and listed["items"][0]["adminName"] == "Ada Obi"
    assert env.client.get(f"/api/v1/admin/pay-ins/{run['id']}", headers=h).json()["execution"] is not None


def test_admin_pay_in_is_idempotent(env):
    uid = make_user(env.Session, "a@example.com")
    add_wallet_rule(env.Session, uid)
    h = {**admin_headers(env), "Idempotency-Key": "same"}
    body = {"userId": str(uid), "amountKobo": 50_000}
    first = env.client.post("/api/v1/admin/pay-ins", headers=h, json=body).json()
    second = env.client.post("/api/v1/admin/pay-ins", headers=h, json=body).json()
    assert first["id"] == second["id"]
    with env.Session() as db:
        assert len(db.scalars(select(Transaction).where(Transaction.kind == "SALARY_INFLOW")).all()) == 1
        assert len(db.scalars(select(AdminPayIn)).all()) == 1


def test_admin_pay_in_refuses_ineligible_users_and_customers_cannot_call_it(env):
    unverified = make_user(env.Session, "u@example.com", kyc="IN_PROGRESS")
    no_account = make_user(env.Session, "n@example.com", salary=False)
    h = admin_headers(env)
    for uid, reason in ((unverified, "KYC not approved"), (no_account, "Salary account not provisioned")):
        res = env.client.post("/api/v1/admin/pay-ins", headers=h, json={"userId": str(uid), "amountKobo": 1000})
        assert res.status_code == 409 and reason in res.json()["detail"]
    ch = user_headers(env, "u@example.com")
    assert env.client.post("/api/v1/admin/pay-ins", headers=ch, json={"userId": str(unverified), "amountKobo": 1000}).status_code == 403
    assert env.client.post("/api/v1/admin/pay-ins", headers=h, json={"userId": str(unverified), "amountKobo": -5}).status_code == 422


def test_admin_pay_in_is_disabled_in_production(env, monkeypatch):
    from app.api.v1 import admin_ops

    uid = make_user(env.Session, "a@example.com")
    h = admin_headers(env)
    monkeypatch.setattr(admin_ops, "get_settings", lambda: SimpleNamespace(app_env="production"))
    assert env.client.post("/api/v1/admin/pay-ins", headers=h, json={"userId": str(uid), "amountKobo": 1000}).status_code == 404


# ------------------------------------------------------------------ reconciliation
def test_reconciliation_clean_then_detects_tampering(env):
    uid = make_user(env.Session, "a@example.com")
    add_wallet_rule(env.Session, uid)
    h = admin_headers(env)
    env.client.post("/api/v1/admin/pay-ins", headers={**h, "Idempotency-Key": "recon-1"}, json={"userId": str(uid), "amountKobo": 100_000})
    clean = env.client.get("/api/v1/admin/reconciliation?provider_check=false", headers=h).json()
    assert clean["ok"] and clean["journalEntriesChecked"] >= 2 and clean["findings"] == []
    with env.Session() as db:  # corrupt one ledger line directly, as a bug or a bad actor would
        line = db.scalars(select(LedgerLine)).first()
        line.amount_kobo += 1
        db.commit()
    bad = env.client.get("/api/v1/admin/reconciliation?provider_check=false", headers=h).json()
    assert not bad["ok"] and bad["findings"][0]["kind"] == "unbalanced_entry"


def test_reconciliation_flags_status_mismatch_with_provider(env):
    from app.services import reconciliation_service as rs
    from app.providers.paystack import TransferResult

    uid = make_user(env.Session, "a@example.com")
    with env.Session() as db:
        db.add(Transaction(user_id=uid, reference="spl:x:1", provider_reference="pspl_abc", kind="BENEFICIARY_PAYOUT",
                           status="Pending", amount_kobo=1000, signed_display_kobo=-1000))
        db.commit()

        class Provider:
            def verify_transfer(self, reference): return TransferResult(reference, "success", "TRF_1")

        report = rs.run_reconciliation(db, Provider())
    assert [f.kind for f in report.findings] == ["status_mismatch"] and not report.ok


# ------------------------------------------------------------------ transfer limit
def test_beneficiary_rule_over_the_transfer_limit_is_skipped_with_reason(env, monkeypatch):
    uid = make_user(env.Session, "a@example.com")
    with env.Session() as db:
        b = Beneficiary(user_id=uid, name="Mum", category="Family", bank_name="Zenith", bank_code="057", account_number="0123456789")
        db.add(b)
        db.flush()
        db.add(SplitRule(user_id=uid, name="Mum", priority=1, rule_type="FIXED_KOBO", value=900_000, destination_type="BENEFICIARY",
                         beneficiary_id=b.id, status="ACTIVE"))
        db.commit()
    monkeypatch.setattr(split_service, "get_settings", lambda: SimpleNamespace(max_single_transfer_kobo=500_000))
    with env.Session() as db:
        salary_service.record_salary_inflow(db, user=db.get(User, uid), amount_kobo=2_000_000, ledger_reference="t2", source="SANDBOX")
        plan, _, _ = split_service.build_plan(db, db.get(User, uid))
    line = plan.lines[0]
    assert line.status == "Skipped" and line.reason == split_service.OVER_LIMIT and line.actual_kobo == 0
    assert plan.remaining_kobo == 2_000_000  # nothing reserved for the blocked rule


# ------------------------------------------------------------------ session revocation
def test_password_reset_signs_out_existing_sessions(env):
    make_user(env.Session, "a@example.com")
    old = user_headers(env, "a@example.com")
    assert env.client.get("/api/v1/bootstrap", headers=old).status_code == 200
    assert reset(env, reset_code(env)).status_code == 200
    assert env.client.get("/api/v1/bootstrap", headers=old).status_code == 401  # the stolen/old token is dead
    fresh = env.client.post("/api/v1/auth/login", json={"email": "a@example.com", "password": NEW_PASSWORD}).json()["accessToken"]
    assert env.client.get("/api/v1/bootstrap", headers={"Authorization": f"Bearer {fresh}"}).status_code == 200


def test_change_password_signs_out_every_session_for_users_and_admins(env):
    make_user(env.Session, "a@example.com")
    first, second = user_headers(env, "a@example.com"), user_headers(env, "a@example.com")
    res = env.client.post("/api/v1/me/change-password", headers=first, json={"currentPassword": PASSWORD, "newPassword": NEW_PASSWORD})
    assert res.status_code == 200
    assert env.client.get("/api/v1/bootstrap", headers=first).status_code == 401
    assert env.client.get("/api/v1/bootstrap", headers=second).status_code == 401
    admin = admin_headers(env)
    assert env.client.post("/api/v1/admin/me/change-password", headers=admin, json={"currentPassword": PASSWORD, "newPassword": NEW_PASSWORD}).status_code == 200
    assert env.client.get("/api/v1/admin/me", headers=admin).status_code == 401


# ------------------------------------------------------------------ sentry
def test_sentry_is_off_without_a_dsn_and_scrubs_secrets_when_on(monkeypatch):
    from app.core import observability

    monkeypatch.setattr(observability, "get_settings", lambda: SimpleNamespace(sentry_dsn="", app_env="test", sentry_traces_sample_rate=0.0, log_level="INFO"))
    assert observability.init_sentry() is False
    monkeypatch.setattr(observability, "get_settings", lambda: SimpleNamespace(sentry_dsn="https://public@o0.ingest.sentry.io/0", app_env="test", sentry_traces_sample_rate=0.0, log_level="INFO"))
    assert observability.init_sentry() is True
    import sentry_sdk
    sentry_sdk.get_client().close()
    event = {"request": {"data": {"password": "hunter2"}, "query_string": "code=123456", "cookies": {"a": "b"},
                         "headers": {"Authorization": "Bearer secret", "X-Paystack-Signature": "sig", "Accept": "json"}},
             "user": {"email": "a@example.com"}}
    clean = observability.scrub_event(event)
    assert "data" not in clean["request"] and "query_string" not in clean["request"] and "user" not in clean
    assert clean["request"]["headers"]["Authorization"] == "[Filtered]" and clean["request"]["headers"]["Accept"] == "json"


# ------------------------------------------------------------------ MFA
def _mfa_codes(env):
    sent = []

    class Mail:
        async def send_mfa_code(self, email, code, minutes=10): sent.append(code)
        async def send_security_alert(self, *a, **k): ...

    account_security.email_provider = Mail()
    return sent


def _enable_mfa(env, email="a@example.com"):
    h = user_headers(env, email)
    sent = _mfa_codes(env)
    cid = env.client.post("/api/v1/me/mfa/start", headers=h).json()["challengeId"]
    assert env.client.post("/api/v1/me/mfa/confirm", headers=h, json={"challengeId": cid, "code": sent[-1]}).status_code == 200
    return sent


def test_mfa_enable_requires_the_emailed_code(env):
    make_user(env.Session, "a@example.com")
    h = user_headers(env, "a@example.com")
    sent = _mfa_codes(env)
    cid = env.client.post("/api/v1/me/mfa/start", headers=h).json()["challengeId"]
    wrong = "000000" if sent[-1] != "000000" else "111111"
    assert env.client.post("/api/v1/me/mfa/confirm", headers=h, json={"challengeId": cid, "code": wrong}).status_code == 400
    with env.Session() as db:
        assert db.scalar(select(User.mfa_enabled)) is False
    assert env.client.post("/api/v1/me/mfa/confirm", headers=h, json={"challengeId": cid, "code": sent[-1]}).status_code == 200
    assert env.client.get("/api/v1/bootstrap", headers=h).json()["user"]["mfaEnabled"] is True


def test_login_with_mfa_needs_the_code_and_issues_no_token_before_it(env):
    make_user(env.Session, "a@example.com")
    sent = _enable_mfa(env)
    res = env.client.post("/api/v1/auth/login", json={"email": "a@example.com", "password": PASSWORD}).json()
    assert res["mfaRequired"] is True and "accessToken" not in res and res["challengeId"]
    sent.append("")  # the login code is emailed in the background
    code = [c for c in sent if c][-1]
    done = env.client.post("/api/v1/auth/mfa/verify", json={"challengeId": res["challengeId"], "code": code})
    assert done.status_code == 200 and done.json()["accessToken"]
    reuse = env.client.post("/api/v1/auth/mfa/verify", json={"challengeId": res["challengeId"], "code": code})
    assert reuse.status_code == 401  # single use


def test_mfa_code_is_burned_after_five_wrong_tries_and_cannot_cross_purposes(env):
    make_user(env.Session, "a@example.com")
    sent = _enable_mfa(env)
    res = env.client.post("/api/v1/auth/login", json={"email": "a@example.com", "password": PASSWORD}).json()
    good = [c for c in sent][-1]
    wrong = "000000" if good != "000000" else "111111"
    for _ in range(5):
        assert env.client.post("/api/v1/auth/mfa/verify", json={"challengeId": res["challengeId"], "code": wrong}).status_code == 401
    assert env.client.post("/api/v1/auth/mfa/verify", json={"challengeId": res["challengeId"], "code": good}).status_code == 401


def test_disable_mfa_needs_password_and_login_is_normal_again(env):
    make_user(env.Session, "a@example.com")
    _enable_mfa(env)
    first = env.client.post("/api/v1/auth/login", json={"email": "a@example.com", "password": PASSWORD}).json()
    assert first.get("mfaRequired")
    h = {"Authorization": "Bearer " + _login_token_via_mfa(env)}
    assert env.client.post("/api/v1/me/mfa/disable", headers=h, json={"password": "wrong"}).status_code == 400
    assert env.client.post("/api/v1/me/mfa/disable", headers=h, json={"password": PASSWORD}).status_code == 200
    assert env.client.post("/api/v1/auth/login", json={"email": "a@example.com", "password": PASSWORD}).json()["accessToken"]


def _login_token_via_mfa(env) -> str:
    sent = _mfa_codes(env)
    res = env.client.post("/api/v1/auth/login", json={"email": "a@example.com", "password": PASSWORD}).json()
    return env.client.post("/api/v1/auth/mfa/verify", json={"challengeId": res["challengeId"], "code": sent[-1]}).json()["accessToken"]


# --- review fixes: retry sign-up, same-password, KYC phone ---------------------------------------
def test_unverified_signup_can_be_retried_but_verified_cannot(env, monkeypatch):
    import app.api.v1.auth as auth_module

    delivered = []

    async def fake_deliver(email, code):
        delivered.append((email, code))

    monkeypatch.setattr(auth_module, "_deliver_code", fake_deliver)
    body = {"fullName": "Retry User", "email": "retry@example.com", "password": "CorrectHorse1234", "confirmPassword": "CorrectHorse1234"}
    assert env.client.post("/api/v1/auth/register", json=body).status_code == 201
    assert env.client.post("/api/v1/auth/register", json=body).status_code == 201  # never verified: retry allowed
    assert len(delivered) == 2
    verify = env.client.post("/api/v1/auth/verify-email", json={"email": "retry@example.com", "code": delivered[-1][1]})
    assert verify.status_code == 200
    again = env.client.post("/api/v1/auth/register", json=body)
    assert again.status_code == 201 and len(delivered) == 2  # same answer as a new sign-up; nothing created or sent


def test_new_password_must_differ_from_current(env):
    make_user(env.Session, "a@example.com")
    headers = user_headers(env, "a@example.com")
    same = env.client.post("/api/v1/me/change-password", headers=headers,
                           json={"currentPassword": PASSWORD, "newPassword": PASSWORD, "confirmPassword": PASSWORD})
    assert same.status_code == 400 and "different" in same.json()["detail"]
    code = reset_code(env)
    assert reset(env, code, pw=PASSWORD).status_code == 400
    assert reset(env, code).status_code == 200  # the code survived the rejected attempt


def test_kyc_start_requires_a_phone_number(env):
    make_user(env.Session, "a@example.com", kyc="NOT_STARTED", phone="")
    headers = user_headers(env, "a@example.com")
    res = env.client.post("/api/v1/kyc/start", headers=headers)
    assert res.status_code == 422 and "phone" in res.json()["detail"].lower()
