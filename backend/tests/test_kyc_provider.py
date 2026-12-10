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
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.deps import get_db
from app.core.database import Base
from app.main import app
from app.models.audit_log import AuditLog
from app.models.payment import KycVerification
from app.models.user import Notification, User
from app.services.kyc_provider import (
    DiditVerificationProvider,
    KycSessionResult,
    VerificationProviderError,
    get_verification_provider,
    map_didit_status,
)
from app.services.webhook_security import verify_didit_signature


@pytest.mark.asyncio
async def test_didit_provider_creates_hosted_session():
    captured_request = None

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal captured_request
        captured_request = request
        return httpx.Response(
            200,
            json={
                "session_id": "didit_sess_001",
                "url": "https://verify.didit.me/en/session/abc",
                "status": "Not Started",
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = DiditVerificationProvider(
            api_key="test-api-key",
            workflow_id="workflow-123",
            client=client,
        )
        result = await provider.start_session(
            user_id=uuid.UUID("f7c93213-685d-4c67-bd2f-176ba335232d"),
            callback_url="https://paysplit.example/kyc",
        )

    assert captured_request is not None
    assert captured_request.method == "POST"
    assert str(captured_request.url) == "https://verification.didit.me/v3/session/"
    assert captured_request.headers["x-api-key"] == "test-api-key"
    assert json.loads(captured_request.content) == {
        "workflow_id": "workflow-123",
        "vendor_data": "f7c93213-685d-4c67-bd2f-176ba335232d",
        "callback": "https://paysplit.example/kyc",
    }
    assert result.session_id == "didit_sess_001"
    assert result.status == "NOT_STARTED"


@pytest.mark.asyncio
async def test_didit_provider_requires_credentials():
    provider = DiditVerificationProvider(api_key="", workflow_id="")
    with pytest.raises(VerificationProviderError, match="DIDIT_API_KEY and DIDIT_WORKFLOW_ID"):
        await provider.start_session(uuid.uuid4(), "https://paysplit.example/kyc")


@pytest.mark.asyncio
async def test_didit_provider_surfaces_safe_validation_detail():
    async def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={"detail": "Invalid workflow_id workflow-123 (test-api-key)"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = DiditVerificationProvider(
            api_key="test-api-key",
            workflow_id="workflow-123",
            client=client,
        )
        with pytest.raises(VerificationProviderError) as error:
            await provider.start_session(uuid.uuid4(), "https://paysplit.example/kyc")

    assert str(error.value) == (
        "Didit session creation failed with HTTP 400: "
        "Invalid workflow_id [redacted] ([redacted])"
    )
    assert "test-api-key" not in str(error.value)


@pytest.mark.asyncio
async def test_didit_provider_surfaces_field_keyed_validation_detail():
    async def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={"callback": "callback must be on an allowed application domain"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = DiditVerificationProvider(
            api_key="test-api-key",
            workflow_id="workflow-123",
            client=client,
        )
        with pytest.raises(VerificationProviderError) as error:
            await provider.start_session(uuid.uuid4(), "http://localhost:5173/kyc")

    assert str(error.value) == (
        "Didit session creation failed with HTTP 400: "
        "callback: callback must be on an allowed application domain"
    )


def test_default_provider_is_didit(monkeypatch):
    import app.services.kyc_provider as provider_module

    settings = SimpleNamespace(
        kyc_provider="didit",
        didit_api_key="test-api-key",
        didit_workflow_id="workflow-123",
        didit_base_url="https://verification.didit.me",
    )
    monkeypatch.setattr(provider_module, "get_settings", lambda: settings)
    provider = get_verification_provider()
    assert isinstance(provider, DiditVerificationProvider)


def test_didit_status_mapping():
    assert map_didit_status("In Review") == "PENDING_REVIEW"
    assert map_didit_status("Approved") == "APPROVED"
    assert map_didit_status("Declined") == "REJECTED"
    assert map_didit_status("Expired") == "ACTION_REQUIRED"


def test_verify_didit_signature_valid_and_expired():
    secret = "didit_webhook_secret_test"
    payload = {"session_id": "sess_123", "status": "Approved"}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), canonical, hashlib.sha256).hexdigest()
    now_ts = int(time.time())

    assert verify_didit_signature(payload, sig, str(now_ts), secret, now_ts=now_ts) is True
    assert verify_didit_signature(payload, sig, str(now_ts - 400), secret, now_ts=now_ts) is False
    assert verify_didit_signature(payload, sig, "not-a-timestamp", secret, now_ts=now_ts) is False
    assert verify_didit_signature(payload, sig, str(now_ts + 400), secret, now_ts=now_ts) is False
    assert verify_didit_signature({"session_id": "tampered"}, sig, str(now_ts), secret, now_ts=now_ts) is False


def test_kyc_start_webhook_approve_and_status(monkeypatch):
    import app.api.v1.auth as auth_module
    import app.api.v1.kyc as kyc_module
    import app.api.v1.webhooks as webhooks_module
    import app.core.security as security_module

    engine = create_engine("sqlite+pysqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    sent_codes = []
    sent_kyc_emails = []

    class FakeEmailProvider:
        async def send_verification_code(self, email: str, code: str) -> None:
            sent_codes.append((email, code))

        async def send_kyc_status_email(self, email: str, status: str, reason: str | None = None) -> None:
            sent_kyc_emails.append((email, status, reason))

    class FakeDiditProvider:
        async def start_session(self, user_id, callback_url: str):
            return KycSessionResult(
                session_id="didit_sess_001",
                verification_url="https://verify.didit.me/en/session/abc",
                status="IN_PROGRESS",
                provider="didit",
                raw_status="Not Started",
            )

    settings = SimpleNamespace(
        jwt_secret_key="test-only-secret-" + "x" * 40,
        jwt_expiry_minutes=30,
        otp_expiry_minutes=10,
        frontend_url="http://localhost:5173",
        didit_webhook_secret="didit_secret_abc",
    )
    fake_email = FakeEmailProvider()
    monkeypatch.setattr(auth_module, "get_settings", lambda: settings)
    monkeypatch.setattr(security_module, "get_settings", lambda: settings)
    monkeypatch.setattr(kyc_module, "get_settings", lambda: settings)
    monkeypatch.setattr(webhooks_module, "get_settings", lambda: settings)
    monkeypatch.setattr(auth_module, "email_provider", fake_email)
    monkeypatch.setattr(webhooks_module, "email_provider", fake_email)
    monkeypatch.setattr(kyc_module, "get_verification_provider", lambda: FakeDiditProvider())

    def override_db():
        session = TestingSession()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = override_db
    from app.core.rate_limit import limiter
    limiter.reset()

    try:
        with TestClient(app) as client:
            client.post(
                "/api/v1/auth/register",
                json={
                    "fullName": "Chidi Obi",
                    "email": "chidi@example.com",
                    "password": "correct horse battery",
                    "confirmPassword": "correct horse battery",
                },
            )
            _, code = sent_codes[-1]
            client.post("/api/v1/auth/verify-email", json={"email": "chidi@example.com", "code": code})
            token = client.post(
                "/api/v1/auth/login",
                json={"email": "chidi@example.com", "password": "correct horse battery"},
            ).json()["accessToken"]
            headers = {"Authorization": f"Bearer {token}"}

            assert client.post("/api/v1/kyc/start", headers=headers).status_code == 422  # phone required first
            assert client.patch("/api/v1/me", headers=headers, json={"phone": "08012345678"}).status_code == 200
            started = client.post("/api/v1/kyc/start", headers=headers)
            assert started.status_code == 200
            assert started.json()["sessionId"] == "didit_sess_001"
            assert started.json()["status"] == "IN_PROGRESS"

            db = TestingSession()
            try:
                verification = db.scalar(
                    select(KycVerification).where(KycVerification.session_id == "didit_sess_001")
                )
                user = db.scalar(select(User).where(User.email == "chidi@example.com"))
                assert verification is not None
                assert verification.provider == "didit"
                assert verification.normalized_status == "IN_PROGRESS"
                assert user is not None and user.kyc_status == "IN_PROGRESS"
            finally:
                db.close()

            webhook_payload = {"session_id": "didit_sess_001", "status": "Approved"}
            canonical = json.dumps(
                webhook_payload,
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=False,
            ).encode("utf-8")
            sig = hmac.new(settings.didit_webhook_secret.encode("utf-8"), canonical, hashlib.sha256).hexdigest()
            now_ts = str(int(time.time()))

            bad_hook = client.post(
                "/api/v1/webhooks/didit",
                json=webhook_payload,
                headers={"X-Signature-V2": "bad", "X-Timestamp": now_ts},
            )
            assert bad_hook.status_code == 401

            ok_hook = client.post(
                "/api/v1/webhooks/didit",
                json=webhook_payload,
                headers={"X-Signature-V2": sig, "X-Timestamp": now_ts},
            )
            assert ok_hook.status_code == 200
            assert ok_hook.json() == {"status": "processed", "kycStatus": "APPROVED"}

            duplicate_hook = client.post(
                "/api/v1/webhooks/didit",
                json=webhook_payload,
                headers={"X-Signature-V2": sig, "X-Timestamp": now_ts},
            )
            assert duplicate_hook.status_code == 200
            assert duplicate_hook.json() == {"status": "duplicate", "kycStatus": "APPROVED"}

            status_res = client.get("/api/v1/kyc/status", headers=headers)
            assert status_res.status_code == 200
            assert status_res.json()["status"] == "APPROVED"
            assert status_res.json()["tierLabel"] == "Tier 2"
            assert sent_kyc_emails == [("chidi@example.com", "APPROVED", None)]

            db = TestingSession()
            try:
                verification = db.scalar(
                    select(KycVerification).where(KycVerification.session_id == "didit_sess_001")
                )
                user = db.scalar(select(User).where(User.email == "chidi@example.com"))
                audit_actions = list(db.scalars(select(AuditLog.action)))
                kyc_notifications = list(
                    db.scalars(
                        select(Notification).where(Notification.title.like("KYC Verification%"))
                    )
                )
                assert verification is not None
                assert verification.provider == "didit"
                assert verification.normalized_status == "APPROVED"
                assert user is not None and user.kyc_status == "APPROVED"
                assert "KYC_STARTED" in audit_actions
                assert audit_actions.count("KYC_APPROVED") == 1
                assert len(kyc_notifications) == 1
            finally:
                db.close()
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(engine)
    
    