from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import BigInteger, Boolean, DateTime, Integer, JSON, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def default_notification_prefs() -> dict:
    return {
        "push": {
            "salaryReceived": True,
            "splitCompleted": True,
            "ruleSkipped": True,
            "weeklySummary": False,
        },
        "sms": {
            "salaryReceived": True,
            "splitCompleted": False,
            "ruleSkipped": True,
            "weeklySummary": False,
        },
        "email": {
            "salaryReceived": True,
            "splitCompleted": True,
            "ruleSkipped": True,
            "weeklySummary": True,
        },
    }


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    account_code: Mapped[str | None] = mapped_column(String(24), unique=True, nullable=True)
    full_name: Mapped[str] = mapped_column(String(160), nullable=False)
    email: Mapped[str] = mapped_column(String(320), unique=True, index=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_email_verified: Mapped[bool] = mapped_column("email_verified", Boolean, default=False, nullable=False)
    role: Mapped[str] = mapped_column(String(20), default="USER", nullable=False)
    country: Mapped[str] = mapped_column(String(8), default="NG", nullable=False)
    phone: Mapped[str] = mapped_column(String(32), default="", nullable=False)
    kyc_status: Mapped[str] = mapped_column(String(32), default="NOT_STARTED", nullable=False)
    kyc_id_type: Mapped[str | None] = mapped_column(String(16), nullable=True)
    kyc_last4: Mapped[str | None] = mapped_column(String(8), nullable=True)
    tier_label: Mapped[str] = mapped_column(String(40), default="Tier 0 (Unverified)", nullable=False)
    dva_bank_name: Mapped[str] = mapped_column(String(120), default="Providus Bank / PaySplit", nullable=False)
    dva_account_number: Mapped[str | None] = mapped_column(String(34), unique=True, nullable=True)
    dva_account_name: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    paystack_customer_code: Mapped[str | None] = mapped_column(String(64), unique=True, nullable=True)
    dva_status: Mapped[str] = mapped_column(String(16), default="NOT_REQUESTED", nullable=False)
    employer_name: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    monthly_salary_kobo: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    expected_payday_day: Mapped[int] = mapped_column(Integer, default=25, nullable=False)
    onboarding_wizard_completed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    notification_prefs: Mapped[dict] = mapped_column(JSON, default=default_notification_prefs, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    mfa_enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)  # email-code second factor at sign-in
    token_version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)  # bumped to sign out every session
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)  # account closure (FR-25)


class MfaChallenge(Base):
    """A pending second-factor code, for either signing in (LOGIN) or switching MFA on (ENABLE)."""

    __tablename__ = "mfa_challenges"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    purpose: Mapped[str] = mapped_column(String(8), nullable=False)
    code_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class PasswordResetCode(Base):
    """One-time password-reset code (stored only as an HMAC digest, like email-verification codes)."""

    __tablename__ = "password_reset_codes"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    code_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class EmailVerificationCode(Base):
    __tablename__ = "email_verification_codes"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    code_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    body: Mapped[str] = mapped_column(String(500), nullable=False)
    read: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    link_to: Mapped[str | None] = mapped_column(String(160), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
