"""Admin: password reset, test salary pay-ins (FR-32) and reconciliation."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, Request, status
from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_admin
from app.api.v1.admin import _eligibility, _ip, _executions_for_admin, _rules_for_admin, _salary_accounts
from app.core.audit import record_audit
from app.core.config import get_settings, sandbox_endpoints_enabled
from app.core.rate_limit import limiter
from app.models.payment import AdminPayIn
from app.models.rule import SplitExecution
from app.models.user import User
from app.providers.paystack import TransferProvider, get_transfer_provider
from app.schemas.admin import (
    AdminPayInList, AdminPayInOut, AdminPayInPreview, AdminPayInRequest, AdminResetPasswordIn,
    ForgotPasswordIn, ReconciliationFindingOut, ReconciliationOut,
)
from app.schemas.auth import MessageResponse
from app.services import account_security, reconciliation_service, split_service, transfer_service
from app.services.ledger_service import get_account_balance_kobo
from app.services.salary_service import record_salary_inflow, sandbox_ledger_reference, send_salary_email, wants_salary_email

router = APIRouter(prefix="/admin", tags=["admin"])
_email = TypeAdapter(EmailStr)


def _norm_email(value: str) -> str:
    try:
        return str(_email.validate_python(value.strip())).lower()
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail="Enter a valid email address") from exc


# ------------------------------------------------------------------ password reset (FR-29)
@router.post("/forgot-password", response_model=MessageResponse)
@limiter.limit("3/hour")
def admin_forgot_password(
    payload: ForgotPasswordIn, request: Request, background_tasks: BackgroundTasks, db: Session = Depends(get_db)
) -> MessageResponse:
    started = account_security.start_password_reset(db, _norm_email(payload.email), "ADMIN", _ip(request))
    if started is not None:
        background_tasks.add_task(account_security.send_reset_email, started[0].email, started[1])
    return MessageResponse(message=account_security.GENERIC_RESET_MESSAGE)


@router.post("/reset-password", response_model=MessageResponse)
@limiter.limit("10/hour")
def admin_reset_password(payload: AdminResetPasswordIn, request: Request, db: Session = Depends(get_db)) -> MessageResponse:
    if payload.newPassword != payload.confirmPassword:
        raise HTTPException(status_code=422, detail="Passwords do not match")
    try:
        ok = account_security.complete_password_reset(
            db, _norm_email(payload.email), payload.code, payload.newPassword, "ADMIN", _ip(request)
        )
    except account_security.SamePasswordError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    if not ok:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="That code is invalid or has expired. Request a new one.")
    return MessageResponse(message="Password updated. You can sign in with your new password.")


# ------------------------------------------------------------------ salary pay-ins (FR-32)
def _customer(db: Session, user_id: str) -> User:
    try:
        uid = uuid.UUID(user_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="User not found") from None
    user = db.scalar(select(User).where(User.id == uid, User.role == "USER"))
    if user is None:
        raise HTTPException(status_code=404, detail="User not found")
    return user


def _out(db: Session, row: AdminPayIn, names: dict[uuid.UUID, str], *, with_execution: bool = False) -> AdminPayInOut:
    execution = None
    if with_execution and row.execution_id:
        found = _executions_for_admin(db, row.user_id, 1, row.execution_id)
        execution = found[0] if found else None
    return AdminPayInOut(
        id=str(row.id), adminId=str(row.admin_id), adminName=names.get(row.admin_id, "Admin"),
        userId=str(row.user_id), userName=names.get(row.user_id, "Unknown user"), amountKobo=row.amount_kobo,
        reference=row.reference, environment=row.environment, status=row.status, splitResult=row.split_result,
        transactionId=str(row.transaction_id) if row.transaction_id else None,
        executionId=str(row.execution_id) if row.execution_id else None,
        createdAt=row.created_at.isoformat(), execution=execution,
    )


def _names(db: Session, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    return {u.id: u.full_name for u in db.scalars(select(User).where(User.id.in_(ids)))} if ids else {}


@router.get("/pay-ins/preview/{user_id}", response_model=AdminPayInPreview)
def preview_pay_in(user_id: str, admin: User = Depends(require_admin), db: Session = Depends(get_db)) -> AdminPayInPreview:
    """What the admin reviews before initiating a pay-in: the salary account and the rules that will run."""
    user = _customer(db, user_id)
    account = _salary_accounts(db, [user.id]).get(user.id)
    eligible, reason = _eligibility(user, account)
    return AdminPayInPreview(
        userId=str(user.id), userName=user.full_name, eligible=eligible, ineligibleReason=reason,
        bankName=user.dva_bank_name, accountNumber=user.dva_account_number or (account.account_number if account else None),
        accountName=user.dva_account_name or user.full_name,
        salaryBalanceKobo=get_account_balance_kobo(db, account.id) if account else 0,
        rules=[r for r in _rules_for_admin(db, user.id) if r.status == "ACTIVE"],
    )


@router.post("/pay-ins", response_model=AdminPayInOut)
@limiter.limit("20/minute")
def create_pay_in(
    payload: AdminPayInRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", min_length=1, max_length=40),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> AdminPayInOut:
    """Credit a verified user's salary account and run their split, through the same code the customer flow uses.

    Test activity is always labelled SANDBOX and is refused outright in production, so it can never pass for a
    live salary receipt. It cannot reach Paystack's real ``charge.success`` flow because no real bank transfer
    happened; the credit path after that point (ledger, transaction, auto-split, payouts) is identical.
    """
    if not sandbox_endpoints_enabled(get_settings()):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")
    user = _customer(db, payload.userId)
    account = _salary_accounts(db, [user.id]).get(user.id)
    eligible, reason = _eligibility(user, account)
    if not eligible:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"User is not eligible for a test pay-in: {reason}")

    if not idempotency_key:
        raise HTTPException(status_code=422, detail="An Idempotency-Key header is required so a double-click cannot credit twice")
    key = idempotency_key
    reference = sandbox_ledger_reference(user.id, f"admin-{key}")
    existing = db.scalar(select(AdminPayIn).where(AdminPayIn.reference == reference))
    if existing is not None:
        return _out(db, existing, _names(db, {existing.admin_id, existing.user_id}), with_execution=True)

    result = record_salary_inflow(db, user=user, amount_kobo=payload.amountKobo, ledger_reference=reference, source="SANDBOX")
    run = None
    if result.status == "posted":
        if wants_salary_email(user):
            background_tasks.add_task(send_salary_email, user.email, payload.amountKobo, True)
        run = split_service.auto_split_after_credit(db, user, result.transaction_id)
        if run is not None and run.status == "executed":
            background_tasks.add_task(transfer_service.dispatch_payouts_in_background, db.get_bind(), user.id)
    row = AdminPayIn(
        admin_id=admin.id, user_id=user.id, amount_kobo=payload.amountKobo, reference=reference, environment="SANDBOX",
        transaction_id=result.transaction_id, execution_id=run.execution_id if run is not None else None,
        status="CONFIRMED" if result.status == "posted" else "DUPLICATE",
        split_result=(run.execution_status or run.status) if run is not None else "No split ran",
    )
    db.add(row)
    record_audit(db, "ADMIN_PAY_IN", admin.id, entity_type="USER", entity_id=user.id, ip_address=_ip(request),
                 metadata_json={"amountKobo": payload.amountKobo, "reference": reference, "split": row.split_result})
    try:
        db.commit()
    except IntegrityError:  # a concurrent identical request recorded it first
        db.rollback()
        row = db.scalar(select(AdminPayIn).where(AdminPayIn.reference == reference))
        if row is None:
            raise HTTPException(status_code=409, detail="The pay-in could not be recorded; check the user's balance before retrying")
    return _out(db, row, _names(db, {row.admin_id, row.user_id}), with_execution=True)


@router.get("/pay-ins", response_model=AdminPayInList)
def list_pay_ins(
    userId: uuid.UUID | None = None,
    page: int = Query(default=1, ge=1),
    pageSize: int = Query(default=20, ge=1, le=100),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> AdminPayInList:
    conditions = [AdminPayIn.user_id == userId] if userId else []
    total = db.scalar(select(func.count()).select_from(AdminPayIn).where(*conditions)) or 0
    rows = db.scalars(
        select(AdminPayIn).where(*conditions).order_by(AdminPayIn.created_at.desc(), AdminPayIn.id).limit(pageSize).offset((page - 1) * pageSize)
    ).all()
    names = _names(db, {r.admin_id for r in rows} | {r.user_id for r in rows})
    return AdminPayInList(items=[_out(db, r, names) for r in rows], total=total, page=page, pageSize=pageSize)


@router.get("/pay-ins/{pay_in_id}", response_model=AdminPayInOut)
def pay_in_detail(pay_in_id: uuid.UUID, admin: User = Depends(require_admin), db: Session = Depends(get_db)) -> AdminPayInOut:
    row = db.get(AdminPayIn, pay_in_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Pay-in run not found")
    return _out(db, row, _names(db, {row.admin_id, row.user_id}), with_execution=True)


# ------------------------------------------------------------------ reconciliation
@router.get("/reconciliation", response_model=ReconciliationOut)
@limiter.limit("6/minute")
def reconciliation(
    request: Request,
    provider_check: bool = Query(default=True, description="Also compare recent payouts with Paystack's own records"),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
    provider: TransferProvider = Depends(get_transfer_provider),
) -> ReconciliationOut:
    report = reconciliation_service.run_reconciliation(db, provider if provider_check and get_settings().transfers_allowed else None)
    record_audit(db, "ADMIN_RECONCILIATION_RUN", admin.id, ip_address=_ip(request),
                 metadata_json={"ok": report.ok, "findings": len(report.findings)})
    db.commit()
    return ReconciliationOut(
        ok=report.ok, checkedAt=report.checkedAt, journalEntriesChecked=report.journalEntriesChecked,
        payoutsChecked=report.payoutsChecked, providerChecked=report.providerChecked, providerAvailable=report.providerAvailable,
        findings=[ReconciliationFindingOut(kind=f.kind, severity=f.severity, message=f.message, reference=f.reference) for f in report.findings],
    )
