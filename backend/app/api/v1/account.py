"""Data export and account closure for the signed-in customer (scope §6 'Data & privacy', FR-25)."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_verified_user
from app.api.v1.rules import list_rules_out
from app.core.audit import record_audit
from app.core.rate_limit import limiter
from app.core.security import verify_password
from app.models.audit_log import AuditLog
from app.models.ledger import Account, AccountType
from app.models.payment import Transaction
from app.models.rule import SplitExecution, SplitRule
from app.models.user import Notification, User
from app.schemas.auth import CloseAccountRequest, MessageResponse
from app.services.beneficiary_service import list_beneficiaries_out
from app.services.ledger_service import get_account_balance_kobo
from app.services.transaction_service import transaction_to_dict
from app.services.wallet_service import list_wallets_out

router = APIRouter(tags=["account"])


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


@router.get("/me/export")
@limiter.limit("5/hour")
def export_my_data(request: Request, user: User = Depends(get_verified_user), db: Session = Depends(get_db)) -> JSONResponse:
    """Everything PaySplit holds about the caller, as a downloadable JSON file. Secrets and password hashes are never included."""
    salary = db.scalar(select(Account).where(Account.user_id == user.id, Account.account_type == AccountType.SALARY))
    txns = db.scalars(select(Transaction).where(Transaction.user_id == user.id).order_by(Transaction.created_at)).all()
    runs = db.scalars(select(SplitExecution).where(SplitExecution.user_id == user.id).order_by(SplitExecution.created_at)).all()
    notes = db.scalars(select(Notification).where(Notification.user_id == user.id).order_by(Notification.created_at)).all()
    audit = db.scalars(select(AuditLog).where(AuditLog.actor_user_id == user.id).order_by(AuditLog.created_at)).all()
    record_audit(db, "DATA_EXPORTED", user.id, entity_type="USER", entity_id=user.id, ip_address=_ip(request))
    db.commit()
    body = {
        "exportedAt": datetime.now(timezone.utc).isoformat(),
        "profile": {
            "id": str(user.id), "fullName": user.full_name, "email": user.email, "country": user.country,
            "phone": user.phone, "kycStatus": user.kyc_status, "kycIdType": user.kyc_id_type, "kycLast4": user.kyc_last4,
            "employerName": user.employer_name, "monthlySalaryKobo": user.monthly_salary_kobo,
            "expectedPaydayDay": user.expected_payday_day, "createdAt": user.created_at.isoformat(),
            "salaryAccount": {"bank": user.dva_bank_name, "accountNumber": user.dva_account_number, "accountName": user.dva_account_name},
            "salaryBalanceKobo": get_account_balance_kobo(db, salary.id) if salary else 0,
        },
        "notificationPreferences": user.notification_prefs,
        "wallets": [w.model_dump() for w in list_wallets_out(db, user.id)],
        "beneficiaries": [b.model_dump() for b in list_beneficiaries_out(db, user.id)],
        "rules": [r.model_dump() for r in list_rules_out(db, user.id)],
        "transactions": [transaction_to_dict(t) for t in txns],
        "splitExecutions": [
            {"id": str(r.id), "payCycle": r.pay_cycle, "trigger": r.trigger_type, "status": r.status,
             "salaryAmountKobo": r.salary_amount_kobo, "remainingKobo": r.remaining_kobo, "createdAt": r.created_at.isoformat()}
            for r in runs
        ],
        "notifications": [{"title": n.title, "body": n.body, "createdAt": n.created_at.isoformat()} for n in notes],
        "activityLog": [{"action": a.action, "at": a.created_at.isoformat(), "ip": a.ip_address} for a in audit],
    }
    return JSONResponse(body, headers={"Content-Disposition": 'attachment; filename="paysplit-data-export.json"'})


@router.post("/me/close", response_model=MessageResponse)
@limiter.limit("3/hour")
def close_my_account(
    payload: CloseAccountRequest, request: Request, user: User = Depends(get_verified_user), db: Session = Depends(get_db)
) -> MessageResponse:
    """Close the account. Financial records are preserved (FR-25); money must be moved out first so none is stranded."""
    if not verify_password(payload.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Password is incorrect")
    salary = db.scalar(select(Account).where(Account.user_id == user.id, Account.account_type == AccountType.SALARY))
    blockers = []
    if salary and get_account_balance_kobo(db, salary.id) > 0:
        blockers.append("salary account still holds money")
    if any(w.balanceKobo > 0 for w in list_wallets_out(db, user.id)):
        blockers.append("a wallet still holds money")
    if db.scalar(select(Transaction.id).where(Transaction.user_id == user.id, Transaction.status.in_(("Pending", "Retrying"))).limit(1)):
        blockers.append("a transfer is still pending")
    if blockers:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Cannot close the account yet: " + "; ".join(blockers) + ".")
    for rule in db.scalars(select(SplitRule).where(SplitRule.user_id == user.id, SplitRule.status == "ACTIVE")):
        rule.status = "PAUSED"  # nothing may ever run for a closed account
    user.closed_at = datetime.now(timezone.utc)
    user.token_version += 1
    record_audit(db, "ACCOUNT_CLOSED", user.id, entity_type="USER", entity_id=user.id, ip_address=_ip(request))
    db.commit()
    return MessageResponse(message="Your account has been closed. Your financial records are retained as required.")
