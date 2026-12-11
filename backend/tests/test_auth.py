from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db, get_verified_user
from app.core.database import Base
from app.main import app
from app.models.audit_log import AuditLog
from app.models.ledger import Account, AccountType
from app.models.user import EmailVerificationCode, User


class FakeEmailProvider:
    def __init__(self):
        self.messages = []
        self.fail = False

    async def send_verification_code(self, email: str, code: str) -> None:
        if self.fail:
            from app.providers.email import EmailDeliveryError
            raise EmailDeliveryError("simulated provider failure")
        self.messages.append((email, code))


@pytest.fixture

def auth_env(monkeypatch):
    import app.api.v1.auth as auth_module
    import app.core.security as security_module

    engine = create_engine("sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    provider = FakeEmailProvider()
    settings = SimpleNamespace(jwt_secret_key="test-only-secret-" + "x" * 40, jwt_expiry_minutes=30, otp_expiry_minutes=10)
    monkeypatch.setattr(auth_module, "get_settings", lambda: settings)
    monkeypatch.setattr(security_module, "get_settings", lambda: settings)
    monkeypatch.setattr(auth_module, "email_provider", provider)

    def override_db():
        session = TestingSession()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_db
    from app.core.rate_limit import limiter
    limiter.reset()
    with TestClient(app) as client:
        yield client, TestingSession, provider
    app.dependency_overrides.pop(get_db, None)
    Base.metadata.drop_all(engine)
    engine.dispose()


def registration_payload(email="sam@example.com"):
    return {"fullName": "Sam Split", "email": email, "password": "correct-horse-battery", "confirmPassword": "correct-horse-battery"}


def test_registration_creates_pending_user_salary_account_and_audit(auth_env):
    client, session_factory, provider = auth_env
    response = client.post("/api/v1/auth/register", json=registration_payload())
    assert response.status_code == 201
    assert provider.messages[0][0] == "sam@example.com"
    assert len(provider.messages[0][1]) == 6
    with session_factory() as db:
        user = db.scalar(select(User).where(User.email == "sam@example.com"))
        account = db.scalar(select(Account).where(Account.user_id == user.id))
        code = db.scalar(select(EmailVerificationCode).where(EmailVerificationCode.user_id == user.id))
        assert user.is_email_verified is False
        assert user.role == "USER"
        assert user.kyc_status == "NOT_STARTED"
        assert user.password_hash.startswith("$argon2id$")
        assert account.account_type == AccountType.SALARY
        audit = db.scalar(select(AuditLog).where(AuditLog.action == "USER_REGISTERED"))
        assert audit.actor_user_id == user.id
        assert audit.ip_address
        assert len(code.code_digest) == 64
        assert provider.messages[0][1] not in code.code_digest


def test_confirmation_mismatch_duplicate_and_failed_delivery_preserve_pending_user(auth_env):
    client, session_factory, provider = auth_env
    bad = registration_payload()
    bad["confirmPassword"] = "different-password"
    assert client.post("/api/v1/auth/register", json=bad).status_code == 422

    provider.fail = True
    response = client.post("/api/v1/auth/register", json=registration_payload())
    assert response.status_code == 503
    with session_factory() as db:
        assert db.scalar(select(User).where(User.email == "sam@example.com")) is not None
    # Never verified, so the same sign-up may be retried (it now sends a fresh code) ...
    provider.fail = False
    assert client.post("/api/v1/auth/register", json=registration_payload()).status_code == 201
    email, code = provider.messages[-1]
    assert client.post("/api/v1/auth/verify-email", json={"email": email, "code": code}).status_code == 200
    # ... but once verified, the response is identical to a fresh sign-up (no way to learn which emails exist),
    # and nothing is created or sent.
    sent = len(provider.messages)
    again = client.post("/api/v1/auth/register", json=registration_payload())
    assert again.status_code == 201 and len(provider.messages) == sent
    with session_factory() as db:
        assert len(db.scalars(select(User).where(User.email == "sam@example.com")).all()) == 1


def test_verification_is_one_use_and_login_returns_token_user(auth_env):
    client, session_factory, provider = auth_env
    assert client.post("/api/v1/auth/register", json=registration_payload()).status_code == 201
    email, code = provider.messages[-1]
    pending_login = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "correct-horse-battery"},
    )
    assert pending_login.status_code == 403
    assert pending_login.json() == {"detail": "Email verification required"}
    valid = {"email": email, "code": code}
    first = client.post("/api/v1/auth/verify-email", json=valid)
    again = client.post("/api/v1/auth/verify-email", json=valid)
    assert first.status_code == again.status_code == 200
    assert first.json() == again.json()
    with session_factory() as db:
        user = db.scalar(select(User).where(User.email == email))
        assert user.is_email_verified is True
        code_row = db.scalar(select(EmailVerificationCode).where(EmailVerificationCode.user_id == user.id))
        assert code_row.used_at is not None

    bad_login = client.post("/api/v1/auth/login", json={"email": email, "password": "wrong-password"})
    assert bad_login.status_code == 401
    assert bad_login.json() == {"detail": "Invalid email or password"}
    login = client.post("/api/v1/auth/login", json={"email": email, "password": "correct-horse-battery"})
    assert login.status_code == 200
    body = login.json()
    assert set(body) == {"accessToken", "user"}
    assert body["user"]["email"] == email
    assert body["user"]["is_email_verified"] is True
    current = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {body['accessToken']}"})
    assert current.status_code == 200
    assert current.json() == body["user"]


def test_resend_is_enumeration_safe_and_replaces_old_code(auth_env):
    client, session_factory, provider = auth_env
    unknown = client.post("/api/v1/auth/resend-verification", json={"email": "missing@example.com"})
    assert unknown.status_code == 200
    assert unknown.json() == {"message": "If the account can be verified, instructions have been sent."}
    client.post("/api/v1/auth/register", json=registration_payload())
    old_code = provider.messages[-1][1]
    resend = client.post("/api/v1/auth/resend-verification", json={"email": "sam@example.com"})
    assert resend.status_code == 200
    new_code = provider.messages[-1][1]
    assert old_code != new_code
    assert client.post("/api/v1/auth/verify-email", json={"email": "sam@example.com", "code": old_code}).status_code == 200
    with session_factory() as db:
        user = db.scalar(select(User).where(User.email == "sam@example.com"))
        assert user.is_email_verified is False
        assert db.scalar(select(EmailVerificationCode).where(EmailVerificationCode.user_id == user.id, EmailVerificationCode.used_at.is_(None))) is not None


def test_verified_email_dependency_blocks_pending_user():
    with pytest.raises(HTTPException) as error:
        get_verified_user(SimpleNamespace(is_email_verified=False))
    assert error.value.status_code == 403
    verified = SimpleNamespace(is_email_verified=True)
    assert get_verified_user(verified) is verified


def test_rate_limits_login_and_verification(auth_env):
    client, _, _ = auth_env
    payload = {"email": "nobody@example.com", "password": "not-the-password"}
    statuses = [client.post("/api/v1/auth/login", json=payload).status_code for _ in range(6)]
    assert statuses == [401] * 5 + [429]
    verification = {"email": "nobody@example.com", "code": "123456"}
    verify_statuses = [client.post("/api/v1/auth/verify-email", json=verification).status_code for _ in range(6)]
    assert verify_statuses == [200] * 5 + [429]


def test_bootstrap_profile_prefs_and_password_change(auth_env):
    client, _, provider = auth_env
    client.post(
        "/api/v1/auth/register",
        json={
            "fullName": "Ada Okafor",
            "email": "ada@example.com",
            "password": "correct horse battery",
            "confirmPassword": "correct horse battery",
        },
    )
    _, code = provider.messages[-1]
    client.post("/api/v1/auth/verify-email", json={"email": "ada@example.com", "code": code})
    token = client.post(
        "/api/v1/auth/login",
        json={"email": "ada@example.com", "password": "correct horse battery"},
    ).json()["accessToken"]
    headers = {"Authorization": f"Bearer {token}"}

    boot = client.get("/api/v1/bootstrap", headers=headers)
    assert boot.status_code == 200
    body = boot.json()
    assert body["user"]["firstName"] == "Ada"
    assert body["user"]["lastName"] == "Okafor"
    assert body["salaryBalanceKobo"] == 0
    assert len(body["notifications"]) == 1

    patched = client.patch(
        "/api/v1/me",
        headers=headers,
        json={
            "country": "NG",
            "phone": "+2348030000000",
            "employerName": "Talent Nation",
            "monthlySalaryKobo": 85_000_000,
            "expectedPaydayDay": 28,
            "onboardingWizardCompleted": True,
        },
    )
    assert patched.status_code == 200
    assert patched.json()["employerName"] == "Talent Nation"
    assert patched.json()["monthlySalaryKobo"] == 85_000_000
    assert patched.json()["expectedPaydayDay"] == 28
    assert patched.json()["onboardingWizardCompleted"] is True

    prefs_payload = {
        "push": {"salaryReceived": False, "splitCompleted": True, "ruleSkipped": True, "weeklySummary": True},
        "sms": {"salaryReceived": True, "splitCompleted": False, "ruleSkipped": False, "weeklySummary": False},
        "email": {"salaryReceived": True, "splitCompleted": True, "ruleSkipped": True, "weeklySummary": False},
    }
    prefs_res = client.put("/api/v1/me/notifications/prefs", headers=headers, json=prefs_payload)
    assert prefs_res.status_code == 200
    assert prefs_res.json() == prefs_payload

    bad_pw = client.post(
        "/api/v1/me/change-password",
        headers=headers,
        json={"currentPassword": "wrong password", "newPassword": "new-secure-password-123"},
    )
    assert bad_pw.status_code == 400

    ok_pw = client.post(
        "/api/v1/me/change-password",
        headers=headers,
        json={"currentPassword": "correct horse battery", "newPassword": "new-secure-password-123"},
    )
    assert ok_pw.status_code == 200

    relogin = client.post(
        "/api/v1/auth/login",
        json={"email": "ada@example.com", "password": "new-secure-password-123"},
    )
    assert relogin.status_code == 200
