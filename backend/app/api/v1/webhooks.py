from __future__ import annotations

import json
import os
import uuid
from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.core.audit import record_audit
from app.core.config import get_settings
from app.models.payment import KycVerification
from app.models.user import Notification, User
from app.providers.paystack import (
    ProviderError,
    TransactionNotFound,
    TransactionVerifier,
    get_dva_provider,
    get_transaction_verifier,
)
from app.services.dva_service import provision_dva_for_user
from app.services.split_service import auto_split_in_background
from app.services import transfer_service
from app.services.salary_service import (
    SalaryAccountMissing,
    ledger_reference_exists,
    paystack_ledger_reference,
    record_salary_inflow,
    send_salary_email,
    wants_salary_email,
)
from app.providers.email import EmailDeliveryError, email_provider
from app.services.kyc_provider import map_didit_status
from app.services.ledger_service import credit_inflow_to_ledger
from app.services.webhook_security import verify_didit_signature, verify_paystack_signature

router = APIRouter(prefix="/webhooks", tags=["webhooks"])

_FINAL_KYC = {"APPROVED", "REJECTED"}
_SOFT_KYC = {"NOT_STARTED", "IN_PROGRESS"}


@router.post("/didit", status_code=status.HTTP_200_OK)
async def didit_webhook(
    request: Request,
    db: Session = Depends(get_db),
    x_signature_v2: str | None = Header(default=None),
    x_timestamp: str | None = Header(default=None),
):
    raw_body = await request.body()
    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON payload") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Expected a JSON object")

    settings = get_settings()
    if not verify_didit_signature(payload, x_signature_v2, x_timestamp, settings.didit_webhook_secret):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid Didit signature")

    session_id = str(payload.get("session_id") or "")
    raw_status = str(payload.get("status") or "")
    vendor_data = payload.get("vendor_data")
    if not session_id:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Missing session_id")

    record = db.scalar(select(KycVerification).where(KycVerification.session_id == session_id))
    user: User | None = None
    if record is not None:
        user = db.get(User, record.user_id)
    elif vendor_data:
        try:
            user = db.get(User, uuid.UUID(str(vendor_data)))
        except ValueError:
            user = None

    if user is None:
        return {"status": "ignored", "reason": "unknown_session"}

    raw_status = raw_status[:64]
    normalized = map_didit_status(raw_status)
    decision = payload.get("decision")
    reason = decision.get("reason") if isinstance(decision, dict) else None
    reason = reason or payload.get("reason")
    reason = str(reason)[:500] if reason else None

    if record is not None:
        if record.normalized_status == normalized and record.raw_status == raw_status:
            return {"status": "duplicate", "kycStatus": normalized}
        record.normalized_status = normalized
        record.raw_status = raw_status or record.raw_status
        record.reason = reason
    else:
        db.add(
            KycVerification(
                user_id=user.id,
                provider="didit",
                session_id=session_id,
                normalized_status=normalized,
                raw_status=raw_status or "Unknown",
                reason=reason,
            )
        )

    # Only the user's NEWEST session may change their status, and a late/out-of-order "in progress" style event must
    # never undo a finished decision (approved -> in progress would silently block their money).
    newest = db.scalar(
        select(KycVerification.session_id).where(KycVerification.user_id == user.id).order_by(KycVerification.created_at.desc()).limit(1)
    )
    is_stale_session = record is not None and newest is not None and newest != session_id
    is_regression = user.kyc_status in _FINAL_KYC and normalized in _SOFT_KYC
    if is_stale_session or is_regression:
        db.commit()
        return {"status": "ignored", "reason": "stale_event", "kycStatus": user.kyc_status}

    user.kyc_status = normalized
    if normalized == "APPROVED":
        user.tier_label = "Tier 2"
    else:
        user.tier_label = "Tier 0 (Unverified)"

    if normalized in {"APPROVED", "REJECTED", "ACTION_REQUIRED"}:
        db.add(
            Notification(
                user_id=user.id,
                title=f"KYC Verification {normalized.replace('_', ' ').title()}",
                body=(
                    "Your identity is verified. Automated salary splitting is now unlocked."
                    if normalized == "APPROVED"
                    else f"Your verification status is {normalized.replace('_', ' ').lower()}."
                    + (f" Reason: {reason}" if reason and normalized in {"REJECTED", "ACTION_REQUIRED"} else "")
                ),
                link_to="/split-rules" if normalized == "APPROVED" else "/kyc",
            )
        )

    record_audit(
        db,
        f"KYC_{normalized}",
        user.id,
        entity_type="KYC",
        entity_id=session_id,
        metadata_json={"raw_status": raw_status},
        ip_address=request.client.host if request.client else None,
    )
    db.commit()

    if normalized in {"APPROVED", "REJECTED"}:
        try:
            await email_provider.send_kyc_status_email(user.email, normalized, str(reason) if reason else None)
        except EmailDeliveryError:
            pass

    if normalized == "APPROVED":
        # Best-effort: a Paystack problem must never make Didit retry or fail this webhook.
        try:
            await run_in_threadpool(provision_dva_for_user, db, user, get_dva_provider())
        except Exception:  # noqa: BLE001 - the service already records failures; the user can retry
            db.rollback()

    return {"status": "processed", "kycStatus": normalized}


@router.post("/paystack", status_code=status.HTTP_200_OK)
async def paystack_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    x_paystack_signature: str | None = Header(default=None),
    db: Session = Depends(get_db),
    verifier: TransactionVerifier = Depends(get_transaction_verifier),
):
    raw_body = await request.body()
    # Read from settings (loads backend/.env); os.getenv would be empty because .env is not exported.
    secret_key = get_settings().paystack_secret_key

    if not verify_paystack_signature(raw_body, x_paystack_signature, secret_key):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Paystack signature",
        )

    try:
        event = json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid JSON payload",
        ) from exc

    if not isinstance(event, dict):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Expected a JSON object")
    event_name = event.get("event")
    data = event.get("data") if isinstance(event.get("data"), dict) else {}

    if event_name in ("dedicatedaccount.assign.success", "dedicatedaccount.assign.failed"):
        return _handle_dva_assignment(db, event_name, data)

    if event_name in ("transfer.success", "transfer.failed", "transfer.reversed"):
        return await _handle_transfer_event(db, event_name, data, background_tasks)

    if event_name != "charge.success":
        return {"status": "ignored", "event": event_name}

    return await _handle_charge_success(db, data, verifier, background_tasks)


def _ignore_charge(db: Session, reference: str | None, reason: str, amount_kobo: int | None = None) -> dict:
    """Acknowledge (200) so Paystack stops retrying, but leave an audit trail for reconciliation."""
    record_audit(
        db, "PAYSTACK_CHARGE_IGNORED", None, entity_type="PAYSTACK", entity_id=reference,
        metadata_json={"reason": reason, "amountKobo": amount_kobo},
    )
    db.commit()
    return {"status": "ignored", "reason": reason}


async def _handle_charge_success(
    db: Session, data: dict, verifier: TransactionVerifier, background_tasks: BackgroundTasks
) -> dict:
    """A payment arrived. Credit the matching user's salary account exactly once."""
    reference = data.get("reference")
    amount_kobo = data.get("amount")
    if (
        not isinstance(reference, str)
        or not reference.strip()
        or not isinstance(amount_kobo, int)
        or isinstance(amount_kobo, bool)
        or amount_kobo <= 0
    ):
        raise HTTPException(status_code=422, detail="Missing or invalid reference/amount in charge.success payload")
    reference = reference.strip()
    if len(reference) > 76:
        return _ignore_charge(db, reference[:76], "reference_too_long", amount_kobo)
    if str(data.get("currency", "NGN")).upper() != "NGN":
        return _ignore_charge(db, reference, "unsupported_currency", amount_kobo)
    if str(data.get("status", "success")).lower() != "success":
        return _ignore_charge(db, reference, "not_successful", amount_kobo)

    authorization = data.get("authorization") if isinstance(data.get("authorization"), dict) else {}
    metadata = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    customer = data.get("customer") if isinstance(data.get("customer"), dict) else {}
    channel = str(data.get("channel") or authorization.get("channel") or "")
    receiver = str(authorization.get("receiver_bank_account_number") or metadata.get("receiver_account_number") or "").strip()

    # Who is this for? Only by our own records (customer code / dedicated account number), never by email alone.
    by_code = (
        db.scalar(select(User).where(User.paystack_customer_code == customer["customer_code"]))
        if customer.get("customer_code")
        else None
    )
    by_account = db.scalar(select(User).where(User.dva_account_number == receiver)) if receiver else None
    if by_code is not None and by_account is not None and by_code.id != by_account.id:
        return _ignore_charge(db, reference, "conflicting_identity", amount_kobo)
    user = by_code or by_account
    if user is None:
        return _ignore_charge(db, reference, "unmatched_customer", amount_kobo)
    if channel != "dedicated_nuban" and not (receiver and user.dva_account_number == receiver):
        return _ignore_charge(db, reference, "not_a_dedicated_account_payment", amount_kobo)

    ledger_reference = paystack_ledger_reference(reference)
    if ledger_reference_exists(db, ledger_reference):  # cheap duplicate check before calling Paystack
        return {"status": "duplicate", "reference": reference}

    # Second opinion: ask Paystack itself whether this payment is real and for this amount.
    try:
        verified = await run_in_threadpool(verifier.verify_transaction, reference)
    except TransactionNotFound:
        return _ignore_charge(db, reference, "reference_not_found_at_paystack", amount_kobo)
    except ProviderError:
        # We could not confirm it. A non-2xx makes Paystack retry later instead of us guessing.
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Could not verify payment yet") from None
    if verified.status.lower() != "success" or verified.amount_kobo != amount_kobo or verified.currency.upper() != "NGN":
        return _ignore_charge(db, reference, "verification_mismatch", amount_kobo)

    try:
        result = record_salary_inflow(
            db, user=user, amount_kobo=amount_kobo, ledger_reference=ledger_reference,
            source="PAYSTACK", provider_reference=reference,
        )
    except SalaryAccountMissing:
        return _ignore_charge(db, reference, "no_salary_account", amount_kobo)

    if result.status == "posted":
        if wants_salary_email(user):
            # After the response is sent: Paystack must get a fast 200, not wait for our email provider.
            background_tasks.add_task(send_salary_email, user.email, amount_kobo)
        # First confirmed payment of the pay cycle = the salary: split it (FR-18). Done after the 200 is sent so a
        # slow split can never make Paystack time out and retry; duplicates are impossible either way.
        background_tasks.add_task(auto_split_in_background, db.get_bind(), user.id, result.transaction_id)
        # ...then send any bank payouts that split created (tasks run in the order they were added).
        background_tasks.add_task(transfer_service.dispatch_payouts_in_background, db.get_bind(), user.id)
    return {"status": "processed" if result.status == "posted" else "duplicate", "reference": reference}


def _handle_dva_assignment(db: Session, event_name: str, data: dict) -> dict:
    """Paystack's asynchronous DVA path: store the number if it arrives by webhook."""
    customer = data.get("customer") or {}
    user = None
    if customer.get("customer_code"):
        user = db.scalar(select(User).where(User.paystack_customer_code == customer["customer_code"]))
    if user is None and customer.get("email"):
        user = db.scalar(select(User).where(User.email == str(customer["email"]).lower()))
    if user is None:
        return {"status": "ignored", "reason": "unknown customer"}

    if event_name.endswith(".failed"):
        if not user.dva_account_number:
            user.dva_status = "FAILED"
            record_audit(db, "DVA_PROVISION_FAILED", user.id, entity_type="USER", entity_id=user.id,
                         metadata_json={"source": "webhook"})
            db.commit()
        return {"status": "processed", "event": event_name}

    account = data.get("dedicated_account") or {}
    number = str(account.get("account_number") or "").strip()
    if not number or user.dva_account_number:  # duplicate delivery or nothing usable: do nothing
        return {"status": "duplicate" if user.dva_account_number else "ignored", "event": event_name}
    user.dva_account_number = number
    user.dva_account_name = str(account.get("account_name") or user.full_name)
    user.dva_bank_name = str((account.get("bank") or {}).get("name") or user.dva_bank_name)
    if customer.get("customer_code") and not user.paystack_customer_code:
        user.paystack_customer_code = customer["customer_code"]
    user.dva_status = "ACTIVE"
    record_audit(db, "DVA_PROVISIONED", user.id, entity_type="USER", entity_id=user.id,
                 metadata_json={"source": "webhook"})
    db.commit()
    return {"status": "processed", "event": event_name}


_TRANSFER_EVENTS = {"transfer.success": transfer_service.SUCCESS, "transfer.failed": transfer_service.FAILED,
                    "transfer.reversed": transfer_service.REVERSED}


async def _handle_transfer_event(db: Session, event_name: str, data: dict, background_tasks: BackgroundTasks) -> dict:
    """Paystack tells us how a payout ended. Events for transfers we did not create (the account is shared) are ignored."""
    reference = str(data.get("reference") or "").strip()
    if not reference:
        return {"status": "ignored", "event": event_name, "reason": "no reference"}
    reason = str(data.get("reason") or data.get("failures") or "").strip() or None
    result = await run_in_threadpool(transfer_service.apply_provider_event, db, reference, _TRANSFER_EVENTS[event_name], reason)
    if result.status == "skipped":
        return {"status": "ignored", "event": event_name, "reason": "not one of our transfers"}
    if result.emails:
        background_tasks.add_task(transfer_service.send_transfer_emails, result.emails)
    return {"status": "duplicate" if result.status == "duplicate" else "processed", "event": event_name}
