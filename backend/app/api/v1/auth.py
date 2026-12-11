from __future__ import annotations

import secrets
import string
from datetime import datetime, timedelta, timezone

from pydantic import BaseModel
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_db, get_verified_user
from app.core.audit import record_audit
from app.core.config import get_settings
from app.core.rate_limit import limiter
from app.core.security import digest_otp, generate_otp, hash_password, issue_access_token, verify_password
from app.models.ledger import Account, AccountType
from app.models.user import EmailVerificationCode, Notification, User, default_notification_prefs
from app.providers.paystack import DedicatedAccountProvider, get_dva_provider
from app.core.phone import normalize_phone
from app.services import account_security, dva_service
from app.api.v1.rules import list_rules_out
from app.services.beneficiary_service import list_beneficiaries_out
from app.services.transaction_service import list_recent_transactions
from app.services.wallet_service import list_wallets_out
from app.providers.email import EmailDeliveryError, email_provider
from app.schemas.auth import (
    AuthResponse,
    BootstrapResponse,
    ChangePasswordRequest,
    CloseAccountRequest,
    ForgotPasswordRequest,
    LoginRequest,
    LoginResponse,
    MessageResponse,
    MfaChallengeOut,
    MfaConfirmRequest,
    MfaVerifyRequest,
    NotificationOut,
    NotificationPrefsSchema,
    ProfileUpdateRequest,
    RegisterRequest,
    ResendVerificationRequest,
    ResetPasswordRequest,
    UserProfileOut,
    UserResponse,
    VerifyEmailRequest,
)

router = APIRouter(prefix="/auth", tags=["auth"])
profile_router = APIRouter(tags=["profile"])
_GENERIC_VERIFICATION_MESSAGE = "If the account can be verified, instructions have been sent."


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _new_account_number() -> str:
    return "PS" + "".join(secrets.choice(string.digits) for _ in range(18))


def _new_account_code() -> str:
    return "USER" + "".join(secrets.choice(string.digits) for _ in range(7))


def _to_user_profile_out(user: User, salary_account_number: str = "") -> UserProfileOut:
    parts = user.full_name.strip().split()
    first_name = parts[0] if parts else "PaySplit"
    last_name = " ".join(parts[1:]) if len(parts) > 1 else ""
    created = user.created_at or datetime.now(timezone.utc)
    return UserProfileOut(
        id=str(user.id),
        accountCode=user.account_code or f"USER{str(user.id)[:7].upper()}",
        firstName=first_name,
        lastName=last_name,
        email=user.email,
        country=user.country,
        phone=user.phone,
        memberSince=created.strftime("%B %Y"),
        kycStatus=user.kyc_status,
        kycIdType=user.kyc_id_type,
        kycLast4=user.kyc_last4,
        tierLabel=user.tier_label,
        dvaBankName=user.dva_bank_name,
        dvaAccountNumber=user.dva_account_number or "",  # never expose the internal PS ledger number
        dvaAccountName=user.dva_account_name or user.full_name,
        dvaStatus=user.dva_status,
        employerName=user.employer_name,
        monthlySalaryKobo=user.monthly_salary_kobo,
        expectedPaydayDay=user.expected_payday_day,
        onboardingWizardCompleted=user.onboarding_wizard_completed,
        mfaEnabled=user.mfa_enabled,
    )


def _store_code(db: Session, user: User, code: str) -> None:
    now = datetime.now(timezone.utc)
    previous_codes = db.scalars(
        select(EmailVerificationCode).where(
            EmailVerificationCode.user_id == user.id,
            EmailVerificationCode.used_at.is_(None),
        )
    ).all()
    for previous in previous_codes:
        previous.used_at = now
    db.add(
        EmailVerificationCode(
            user_id=user.id,
            code_digest=digest_otp(code, user.id),
            expires_at=now + timedelta(minutes=get_settings().otp_expiry_minutes),
        )
    )


async def _deliver_code(email: str, code: str) -> None:
    await email_provider.send_verification_code(email, code)


_MAX_CODE_ATTEMPTS = 5
_DUMMY_HASH = hash_password("timing-equaliser-not-a-real-password")


@router.get("/me", response_model=UserResponse)
def current_user(user: User = Depends(get_current_user)) -> UserResponse:
    return UserResponse(
        id=str(user.id),
        full_name=user.full_name,
        email=user.email,
        is_email_verified=user.is_email_verified,
    )


@router.post("/register", response_model=MessageResponse, status_code=status.HTTP_201_CREATED)
@limiter.limit("10/hour")
async def register(
    payload: RegisterRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> MessageResponse:
    email = str(payload.email).lower()
    existing = db.scalar(select(User).where(User.email == email))
    if existing is not None:
        generic = MessageResponse(message="Registration successful. Check your email for a verification code.")
        if existing.is_email_verified or existing.role != "USER" or existing.closed_at is not None:
            # Same answer as a brand-new sign-up, so this endpoint cannot be used to discover who has an account.
            return generic
        # Registered earlier but never verified (for example the code email failed): send a fresh code. The password
        # and name already on the account are NOT replaced, or anyone could take over a pending sign-up.
        code = generate_otp()
        _store_code(db, existing, code)
        db.commit()
        try:
            await _deliver_code(email, code)
        except EmailDeliveryError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Verification email could not be sent; request another code",
            ) from exc
        return generic

    user = User(
        account_code=_new_account_code(),
        full_name=payload.full_name,
        email=email,
        password_hash=hash_password(payload.password),
        dva_account_name=payload.full_name,
    )
    code = generate_otp()
    try:
        db.add(user)
        db.flush()
        db.add(
            Account(
                user_id=user.id,
                account_type=AccountType.SALARY,
                account_number=_new_account_number(),
                currency="NGN",
            )
        )
        db.add(
            Notification(
                user_id=user.id,
                title="Welcome to PaySplit",
                body="Complete KYC verification to unlock automated salary splitting.",
                link_to="/kyc",
            )
        )
        _store_code(db, user, code)
        record_audit(
            db,
            "USER_REGISTERED",
            user.id,
            entity_type="USER",
            entity_id=user.id,
            ip_address=_client_ip(request),
        )
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists",
        ) from exc
    except Exception:
        db.rollback()
        raise

    try:
        await _deliver_code(email, code)
    except EmailDeliveryError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Verification email could not be sent; request another code",
        ) from exc
    return MessageResponse(message="Registration successful. Check your email for a verification code.")


@router.post("/verify-email", response_model=MessageResponse)
@limiter.limit("5/minute")
async def verify_email(
    payload: VerifyEmailRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> MessageResponse:
    email = str(payload.email).lower()
    user = db.scalar(select(User).where(User.email == email))
    now = datetime.now(timezone.utc)
    if user and not user.is_email_verified:
        candidates = db.scalars(
            select(EmailVerificationCode)
            .where(
                EmailVerificationCode.user_id == user.id,
                EmailVerificationCode.used_at.is_(None),
            )
            .order_by(EmailVerificationCode.created_at.desc())
        ).all()
        item = candidates[0] if candidates else None  # newest code only: sending a new one voids the older ones
        if item is not None:
            expiry = item.expires_at
            if expiry.tzinfo is None:
                expiry = expiry.replace(tzinfo=timezone.utc)
            if expiry <= now or item.attempts >= _MAX_CODE_ATTEMPTS:
                item.used_at = now  # expired or guessed at too often: this code is dead, ask for a new one
                db.commit()
            elif secrets.compare_digest(item.code_digest, digest_otp(payload.code, user.id)):
                item.used_at = now
                user.is_email_verified = True
                record_audit(
                    db,
                    "EMAIL_VERIFIED",
                    user.id,
                    entity_type="USER",
                    entity_id=user.id,
                    ip_address=_client_ip(request),
                )
                db.commit()
            else:
                item.attempts += 1  # five wrong guesses burn the code, so a 6-digit code cannot be brute-forced
                db.commit()
    return MessageResponse(message=_GENERIC_VERIFICATION_MESSAGE)


@router.post("/resend-verification", response_model=MessageResponse)
@limiter.limit("3/hour")
async def resend_verification(
    payload: ResendVerificationRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> MessageResponse:
    user = db.scalar(select(User).where(User.email == str(payload.email).lower()))
    if user is None or user.is_email_verified:
        return MessageResponse(message=_GENERIC_VERIFICATION_MESSAGE)

    code = generate_otp()
    _store_code(db, user, code)
    record_audit(
        db,
        "VERIFICATION_RESENT",
        user.id,
        entity_type="USER",
        entity_id=user.id,
        ip_address=_client_ip(request),
    )
    db.commit()
    try:
        await _deliver_code(user.email, code)
    except EmailDeliveryError:
        pass
    return MessageResponse(message=_GENERIC_VERIFICATION_MESSAGE)


@router.post("/forgot-password", response_model=MessageResponse)
@limiter.limit("3/hour")
async def forgot_password(
    payload: ForgotPasswordRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> MessageResponse:
    started = account_security.start_password_reset(db, str(payload.email), "USER", _client_ip(request))
    if started is not None:
        background_tasks.add_task(account_security.send_reset_email, started[0].email, started[1])
    return MessageResponse(message=account_security.GENERIC_RESET_MESSAGE)


@router.post("/reset-password", response_model=MessageResponse)
@limiter.limit("10/hour")
def reset_password(
    payload: ResetPasswordRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> MessageResponse:
    try:
        ok = account_security.complete_password_reset(
            db, str(payload.email), payload.code, payload.newPassword, "USER", _client_ip(request)
        )
    except account_security.SamePasswordError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if not ok:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="That code is invalid or has expired. Request a new one.")
    return MessageResponse(message="Password updated. You can sign in with your new password.")


@router.post("/login", response_model=LoginResponse, response_model_exclude_none=True)
@limiter.limit("5/minute")
def login(
    payload: LoginRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> LoginResponse:
    user = db.scalar(select(User).where(User.email == str(payload.email).lower()))
    if user is None:
        verify_password(payload.password, _DUMMY_HASH)  # same work as a real check: timing must not reveal unknown emails
    if user is None or user.closed_at is not None or not verify_password(payload.password, user.password_hash):
        record_audit(
            db,
            "LOGIN_FAILED",
            user.id if user else None,
            entity_type="USER" if user else None,
            entity_id=user.id if user else None,
            ip_address=_client_ip(request),
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )
    if not user.is_email_verified:
        record_audit(
            db,
            "LOGIN_BLOCKED_UNVERIFIED",
            user.id,
            entity_type="USER",
            entity_id=user.id,
            ip_address=_client_ip(request),
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Email verification required",
        )

    if user.mfa_enabled:
        challenge, code = account_security.create_mfa_challenge(db, user, "LOGIN")
        record_audit(db, "MFA_CHALLENGE_SENT", user.id, entity_type="USER", entity_id=user.id, ip_address=_client_ip(request))
        db.commit()
        background_tasks.add_task(account_security.send_mfa_email, user.email, code)
        return LoginResponse(mfaRequired=True, challengeId=str(challenge.id))
    return _finish_login(db, user, request, background_tasks)


def _finish_login(db: Session, user: User, request: Request, background_tasks: BackgroundTasks) -> LoginResponse:
    new_network = account_security.note_login(db, user, _client_ip(request))  # must run before this login is logged
    record_audit(db, "LOGIN", user.id, entity_type="USER", entity_id=user.id, ip_address=_client_ip(request))
    db.commit()
    if new_network:
        background_tasks.add_task(
            account_security.send_security_alert_email, user.email, "new sign-in",
            f"Your PaySplit account was just signed in to from a new network address ({_client_ip(request)}).",
        )
    return LoginResponse(
        accessToken=issue_access_token(user.id, user.email, user.is_email_verified, user.token_version),
        user=UserResponse(id=str(user.id), full_name=user.full_name, email=user.email, is_email_verified=user.is_email_verified),
    )


@router.post("/mfa/verify", response_model=LoginResponse, response_model_exclude_none=True)
@limiter.limit("10/minute")
def verify_mfa_login(
    payload: MfaVerifyRequest, request: Request, background_tasks: BackgroundTasks, db: Session = Depends(get_db)
) -> LoginResponse:
    user = account_security.check_mfa_challenge(db, payload.challengeId, payload.code, "LOGIN")
    if user is None:
        record_audit(db, "MFA_FAILED", None, ip_address=_client_ip(request))
        db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="That code is invalid or has expired. Sign in again to get a new one.")
    return _finish_login(db, user, request, background_tasks)


@profile_router.get("/bootstrap", response_model=BootstrapResponse)
def bootstrap(
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> BootstrapResponse:
    salary_account = db.scalar(
        select(Account).where(Account.user_id == user.id, Account.account_type == AccountType.SALARY)
    )
    salary_balance_kobo = salary_account.derived_balance_kobo if salary_account else 0
    notifs = db.scalars(
        select(Notification).where(Notification.user_id == user.id).order_by(Notification.created_at.desc()).limit(20)
    ).all()
    prefs = user.notification_prefs or default_notification_prefs()
    return BootstrapResponse(
        user=_to_user_profile_out(user, salary_account.account_number if salary_account else ""),
        salaryBalanceKobo=salary_balance_kobo,
        wallets=[w.model_dump() for w in list_wallets_out(db, user.id)],
        beneficiaries=[b.model_dump() for b in list_beneficiaries_out(db, user.id)],
        rules=[r.model_dump() for r in list_rules_out(db, user.id)],
        transactions=list_recent_transactions(db, user.id),
        notifications=[
            NotificationOut(
                id=str(n.id),
                title=n.title,
                body=n.body,
                createdAt=n.created_at.isoformat(),
                read=n.read,
                linkTo=n.link_to,
            )
            for n in notifs
        ],
        notificationPrefs=NotificationPrefsSchema.model_validate(prefs),
    )


@profile_router.patch("/me", response_model=UserProfileOut)
def update_profile(
    payload: ProfileUpdateRequest,
    request: Request,
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> UserProfileOut:
    data = payload.model_dump(exclude_unset=True)
    if "firstName" in data or "lastName" in data:
        parts = user.full_name.strip().split()
        first = (data.get("firstName") or "").strip() or (parts[0] if parts else "")
        last = (data.get("lastName") or "").strip() if "lastName" in data else (" ".join(parts[1:]) if len(parts) > 1 else "")
        user.full_name = f"{first} {last}".strip()
    if "country" in data and data["country"] is not None:
        user.country = data["country"].strip().upper()
    if "phone" in data and data["phone"] is not None:
        phone = data["phone"].strip()
        if phone:
            try:
                phone = normalize_phone(user.country, phone)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        user.phone = phone
    if "employerName" in data and data["employerName"] is not None:
        user.employer_name = data["employerName"].strip()
    if "monthlySalaryKobo" in data and data["monthlySalaryKobo"] is not None:
        user.monthly_salary_kobo = data["monthlySalaryKobo"]
    if "expectedPaydayDay" in data and data["expectedPaydayDay"] is not None:
        user.expected_payday_day = data["expectedPaydayDay"]
    if "onboardingWizardCompleted" in data and data["onboardingWizardCompleted"] is not None:
        user.onboarding_wizard_completed = data["onboardingWizardCompleted"]

    record_audit(db, "PROFILE_UPDATED", user.id, entity_type="USER", entity_id=user.id, ip_address=_client_ip(request))
    db.commit()
    db.refresh(user)
    return _to_user_profile_out(user)


@profile_router.put("/me/notifications/prefs", response_model=NotificationPrefsSchema)
def update_notification_prefs(
    payload: NotificationPrefsSchema,
    request: Request,
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> NotificationPrefsSchema:
    user.notification_prefs = payload.model_dump()
    record_audit(
        db,
        "NOTIFICATION_PREFS_UPDATED",
        user.id,
        entity_type="USER",
        entity_id=user.id,
        ip_address=_client_ip(request),
    )
    db.commit()
    return payload


@profile_router.post("/me/change-password", response_model=MessageResponse)
def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> MessageResponse:
    if not verify_password(payload.currentPassword, user.password_hash):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Current password is incorrect")
    if verify_password(payload.newPassword, user.password_hash):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="New password must be different from your current password")
    user.password_hash = hash_password(payload.newPassword)
    user.token_version += 1  # every existing session ends, including this one
    record_audit(db, "PASSWORD_CHANGED", user.id, entity_type="USER", entity_id=user.id, ip_address=_client_ip(request))
    db.add(Notification(user_id=user.id, title="Password changed", body="Your password was changed.", link_to="/profile"))
    db.commit()
    background_tasks.add_task(
        account_security.send_security_alert_email, user.email, "password changed", "The password on your PaySplit account was just changed."
    )
    return MessageResponse(message="Password updated successfully.")


class DvaOut(BaseModel):
    status: str
    dvaStatus: str
    accountNumber: str | None = None
    accountName: str | None = None
    bankName: str | None = None
    missing: list[str] = []
    detail: str | None = None


@profile_router.post("/me/dva", response_model=DvaOut)
@limiter.limit("5/hour")
def provision_my_dva(
    request: Request,
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
    provider: DedicatedAccountProvider = Depends(get_dva_provider),
) -> DvaOut:
    """Create (or retry creating) the caller's dedicated salary account. Idempotent."""
    result = dva_service.provision_dva_for_user(db, user, provider)
    user = db.get(User, user.id)  # reload: the service committed and may have changed the row
    out = DvaOut(
        status=result.status,
        dvaStatus=user.dva_status,
        accountNumber=user.dva_account_number,
        accountName=user.dva_account_name if user.dva_account_number else None,
        bankName=user.dva_bank_name if user.dva_account_number else None,
        missing=result.missing,
        detail=result.detail,
    )
    if result.status == dva_service.NOT_ELIGIBLE:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=result.detail)
    if result.status == dva_service.MISSING:
        raise HTTPException(status_code=422, detail=result.detail)
    if result.status == dva_service.FAILED:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Could not create your salary account right now. Please try again shortly.")
    return out


# ------------------------------------------------------------------ MFA settings
@profile_router.post("/me/mfa/start", response_model=MfaChallengeOut)
@limiter.limit("5/hour")
def start_enable_mfa(
    request: Request, background_tasks: BackgroundTasks, user: User = Depends(get_verified_user), db: Session = Depends(get_db)
) -> MfaChallengeOut:
    """Send a code to the account email; confirming it proves the email works before MFA is switched on."""
    if user.mfa_enabled:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Two-step verification is already on")
    challenge, code = account_security.create_mfa_challenge(db, user, "ENABLE")
    db.commit()
    background_tasks.add_task(account_security.send_mfa_email, user.email, code)
    return MfaChallengeOut(challengeId=str(challenge.id))


@profile_router.post("/me/mfa/confirm", response_model=MessageResponse)
@limiter.limit("10/hour")
def confirm_enable_mfa(
    payload: MfaConfirmRequest, request: Request, user: User = Depends(get_verified_user), db: Session = Depends(get_db)
) -> MessageResponse:
    if account_security.check_mfa_challenge(db, payload.challengeId, payload.code, "ENABLE", expected_user=user) is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="That code is invalid or has expired.")
    user.mfa_enabled = True
    db.add(Notification(user_id=user.id, title="Two-step verification on", body="You will be asked for an emailed code when you sign in.", link_to="/profile"))
    record_audit(db, "MFA_ENABLED", user.id, entity_type="USER", entity_id=user.id, ip_address=_client_ip(request))
    db.commit()
    return MessageResponse(message="Two-step verification is on.")


@profile_router.post("/me/mfa/disable", response_model=MessageResponse)
@limiter.limit("5/hour")
def disable_mfa(
    payload: CloseAccountRequest, request: Request, background_tasks: BackgroundTasks,
    user: User = Depends(get_verified_user), db: Session = Depends(get_db),
) -> MessageResponse:
    if not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Password is incorrect")
    user.mfa_enabled = False
    record_audit(db, "MFA_DISABLED", user.id, entity_type="USER", entity_id=user.id, ip_address=_client_ip(request))
    db.commit()
    background_tasks.add_task(account_security.send_security_alert_email, user.email, "two-step verification turned off",
                              "Two-step verification was turned off on your PaySplit account.")
    return MessageResponse(message="Two-step verification is off.")
