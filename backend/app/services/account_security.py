"""Password reset, security alerts, data export and account closure (shared by customers and admins)."""
from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.audit import record_audit
from app.core.config import get_settings
from app.core.security import digest_otp, generate_otp, hash_password
from app.models.audit_log import AuditLog
from app.models.user import MfaChallenge, Notification, PasswordResetCode, User
from app.providers.email import email_provider

MAX_RESET_ATTEMPTS = 5
GENERIC_RESET_MESSAGE = "If an account exists for that email, a reset code has been sent."


def _digest(code: str, user: User) -> str:
    return digest_otp(f"reset:{code}", user.id)


def start_password_reset(db: Session, email: str, role: str, ip: str | None) -> tuple[User, str] | None:
    """Create a code for an active account of `role`. Returns None (and does nothing visible) otherwise.

    The caller always answers with the same generic message, so this cannot be used to discover accounts.
    """
    user = db.scalar(select(User).where(User.email == email.lower()))
    if user is None or user.closed_at is not None or (user.role == "ADMIN") != (role == "ADMIN"):
        return None
    now = datetime.now(timezone.utc)
    for old in db.scalars(select(PasswordResetCode).where(PasswordResetCode.user_id == user.id, PasswordResetCode.used_at.is_(None))):
        old.used_at = now  # only the newest code works
    code = generate_otp()
    db.add(PasswordResetCode(
        user_id=user.id, code_digest=_digest(code, user),
        expires_at=now + timedelta(minutes=get_settings().otp_expiry_minutes),
    ))
    record_audit(db, "ADMIN_PASSWORD_RESET_REQUESTED" if role == "ADMIN" else "PASSWORD_RESET_REQUESTED", user.id,
                 entity_type="USER", entity_id=user.id, ip_address=ip)
    db.commit()
    return user, code


class SamePasswordError(ValueError):
    pass


def complete_password_reset(db: Session, email: str, code: str, new_password: str, role: str, ip: str | None) -> bool:
    user = db.scalar(select(User).where(User.email == email.lower()))
    if user is None or user.closed_at is not None or (user.role == "ADMIN") != (role == "ADMIN"):
        return False
    now = datetime.now(timezone.utc)
    pending = db.scalars(
        select(PasswordResetCode).where(PasswordResetCode.user_id == user.id, PasswordResetCode.used_at.is_(None))
        .order_by(PasswordResetCode.created_at.desc()).limit(1)
    ).first()
    if pending is None:
        return False
    expiry = pending.expires_at if pending.expires_at.tzinfo else pending.expires_at.replace(tzinfo=timezone.utc)
    if expiry <= now or pending.attempts >= MAX_RESET_ATTEMPTS:
        pending.used_at = now
        db.commit()
        return False
    if not secrets.compare_digest(pending.code_digest, _digest(code, user)):
        pending.attempts += 1  # five wrong guesses burn the code, so a 6-digit code cannot be brute-forced
        db.commit()
        return False
    from app.core.security import verify_password
    if verify_password(new_password, user.password_hash):
        # Only reached with a correct code, so this reveals nothing to a guesser. The code stays valid.
        raise SamePasswordError("New password must be different from your current password")
    pending.used_at = now
    user.password_hash = hash_password(new_password)
    user.token_version += 1  # a reset signs out every device, which is the point of resetting
    db.add(Notification(user_id=user.id, title="Password changed", body="Your password was reset.", link_to="/profile"))
    record_audit(db, "ADMIN_PASSWORD_RESET" if role == "ADMIN" else "PASSWORD_RESET", user.id,
                 entity_type="USER", entity_id=user.id, ip_address=ip)
    db.commit()
    return True


async def send_reset_email(email: str, code: str) -> None:
    try:
        await email_provider.send_password_reset_code(email, code, get_settings().otp_expiry_minutes)
    except Exception:  # noqa: BLE001 - never reveal (or fail on) delivery problems to the requester
        pass


async def send_security_alert_email(email: str, title: str, detail: str) -> None:
    try:
        await email_provider.send_security_alert(email, title, detail)
    except Exception:  # noqa: BLE001
        pass


def note_login(db: Session, user: User, ip: str | None) -> bool:
    """Record an in-app alert when a sign-in comes from an address this account has not used before."""
    if not ip:
        return False
    seen = db.scalar(
        select(func.count()).select_from(AuditLog).where(
            AuditLog.actor_user_id == user.id, AuditLog.action == "LOGIN", AuditLog.ip_address == ip
        )
    )
    first_login = not db.scalar(
        select(func.count()).select_from(AuditLog).where(AuditLog.actor_user_id == user.id, AuditLog.action == "LOGIN")
    )
    if seen or first_login:  # the very first login is the user setting up, not a new device
        return False
    db.add(Notification(
        user_id=user.id, title="New sign-in", link_to="/profile",
        body=f"Your account was accessed from a new network address ({ip}). If this wasn't you, change your password.",
    ))
    return True


# ------------------------------------------------------------------ MFA (email code)
MAX_MFA_ATTEMPTS = 5


def create_mfa_challenge(db: Session, user: User, purpose: str) -> tuple[MfaChallenge, str]:
    """Start a challenge. Older open challenges for the same purpose are cancelled: only the newest code works."""
    now = datetime.now(timezone.utc)
    for old in db.scalars(select(MfaChallenge).where(MfaChallenge.user_id == user.id, MfaChallenge.purpose == purpose, MfaChallenge.used_at.is_(None))):
        old.used_at = now
    code = generate_otp()
    challenge = MfaChallenge(
        user_id=user.id, purpose=purpose, code_digest=digest_otp(f"mfa:{purpose}:{code}", user.id),
        expires_at=now + timedelta(minutes=get_settings().otp_expiry_minutes),
    )
    db.add(challenge)
    db.flush()
    return challenge, code


def check_mfa_challenge(db: Session, challenge_id, code: str, purpose: str, expected_user: User | None = None) -> User | None:
    """Return the user if the code is right (and burn the challenge); otherwise None. Five wrong tries burn it too."""
    try:
        challenge = db.get(MfaChallenge, uuid.UUID(str(challenge_id)))
    except ValueError:  # malformed id
        return None
    if challenge is None or challenge.purpose != purpose or challenge.used_at is not None:
        return None
    if expected_user is not None and challenge.user_id != expected_user.id:
        return None
    now = datetime.now(timezone.utc)
    expiry = challenge.expires_at if challenge.expires_at.tzinfo else challenge.expires_at.replace(tzinfo=timezone.utc)
    user = db.get(User, challenge.user_id)
    if user is None or user.closed_at is not None or expiry <= now or challenge.attempts >= MAX_MFA_ATTEMPTS:
        challenge.used_at = now
        db.commit()
        return None
    if not secrets.compare_digest(challenge.code_digest, digest_otp(f"mfa:{purpose}:{code}", user.id)):
        challenge.attempts += 1
        db.commit()
        return None
    challenge.used_at = now
    return user  # caller commits together with whatever this unlocks


async def send_mfa_email(email: str, code: str) -> None:
    try:
        await email_provider.send_mfa_code(email, code, get_settings().otp_expiry_minutes)
    except Exception:  # noqa: BLE001
        pass
