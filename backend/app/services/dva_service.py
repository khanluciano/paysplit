"""Provision a Paystack dedicated virtual account (DVA) for a KYC-approved user and store it."""
from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.audit import record_audit
from app.core.config import get_settings
from app.models.user import Notification, User
from app.providers.paystack import DedicatedAccountError, DedicatedAccountProvider, ProviderError

# Outcomes
ACTIVE = "ACTIVE"            # provisioned now
ALREADY = "ALREADY"          # user already had one; nothing was called or changed
NOT_ELIGIBLE = "NOT_ELIGIBLE"  # KYC is not approved
MISSING = "MISSING"          # profile data Paystack needs is missing (see `missing`)
FAILED = "FAILED"            # Paystack failed; safe to retry


@dataclass
class DvaResult:
    status: str
    missing: list[str] = field(default_factory=list)
    detail: str | None = None


def _split_name(full_name: str) -> tuple[str, str]:
    parts = full_name.strip().split()
    return (parts[0] if parts else ""), " ".join(parts[1:])


def provision_dva_for_user(db: Session, user: User, provider: DedicatedAccountProvider) -> DvaResult:
    """Idempotent. Safe to call from the Didit webhook, a user retry, or the backfill script."""
    # Lock the row so two concurrent calls cannot create two accounts for one user.
    # populate_existing: the caller's session may already hold a stale copy of this user, and the
    # state we must check (has a DVA been created while we waited for the lock?) has to be fresh.
    locked = db.execute(
        select(User).where(User.id == user.id).with_for_update().execution_options(populate_existing=True)
    ).scalar_one()
    if locked.dva_account_number:
        db.rollback()  # release the lock; nothing changed
        return DvaResult(ALREADY)
    if locked.kyc_status != "APPROVED":
        db.rollback()
        return DvaResult(NOT_ELIGIBLE, detail="Identity verification must be approved first")

    first, last = _split_name(locked.full_name)
    missing = [
        label
        for label, ok in (("first and last name", bool(first and last)), ("phone number", bool(locked.phone.strip())))
        if not ok
    ]
    if missing:
        db.rollback()
        return DvaResult(MISSING, missing=missing, detail="Add " + " and ".join(missing) + " to your profile")

    try:
        customer_code = locked.paystack_customer_code or provider.create_customer(
            locked.email, first, last, locked.phone.strip()
        )
        locked.paystack_customer_code = customer_code  # reusable on retry even if the account step fails
        account = provider.create_dedicated_account(customer_code, get_settings().dva_preferred_bank)
    except (ProviderError, DedicatedAccountError) as exc:
        locked.dva_status = FAILED
        record_audit(
            db, "DVA_PROVISION_FAILED", locked.id, entity_type="USER", entity_id=locked.id,
            metadata_json={"reason": str(exc)[:200]},
        )
        db.commit()
        return DvaResult(FAILED, detail=str(exc))

    locked.dva_account_number = account.account_number
    locked.dva_account_name = account.account_name
    locked.dva_bank_name = account.bank_name
    locked.dva_status = ACTIVE
    db.add(
        Notification(
            user_id=locked.id,
            title="Your salary account is ready",
            body=f"Share {account.bank_name} account {account.account_number} with your employer to receive salary.",
            link_to="/dashboard",
        )
    )
    record_audit(
        db, "DVA_PROVISIONED", locked.id, entity_type="USER", entity_id=locked.id,
        metadata_json={"bank": account.bank_name},  # the account number itself is not logged
    )
    db.commit()
    return DvaResult(ACTIVE)
