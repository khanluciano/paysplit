from __future__ import annotations

import uuid
from datetime import date, datetime, time, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import get_db, require_admin
from app.core.audit import record_audit
from app.core.phone import normalize_phone
from app.core.rate_limit import limiter
from app.core.security import hash_password, issue_access_token, verify_password
from app.models.ledger import Account, AccountType
from app.models.payment import KycVerification, Transaction
from app.models.user import User
from app.schemas.admin import (
    AdminAuthResponse,
    AdminProfileOut,
    AdminProfileUpdate,
    AdminSalaryAccountOut,
    AdminStatsOut,
    AdminTransactionList,
    AdminTransactionOut,
    AdminUserDetail,
    AdminUserList,
    AdminUserRow,
)
from app.schemas.auth import ChangePasswordRequest, LoginRequest, MessageResponse, UserResponse
from app.services.ledger_service import get_account_balance_kobo
from app.models.payment import Beneficiary, Wallet
from app.models.rule import SplitExecution, SplitExecutionItem
from app.schemas.admin import AdminExecutionOut, AdminRuleOut
from app.schemas.rule import PlanLineOut
from app.api.v1.rules import list_rules_out
from app.services.beneficiary_service import list_beneficiaries_out
from app.services.wallet_service import list_wallets_out

router = APIRouter(prefix="/admin", tags=["admin"])

SALARY_KIND = "SALARY_INFLOW"
_MAX_PAGE_SIZE = 100


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _split_name(full_name: str) -> tuple[str, str]:
    parts = full_name.strip().split()
    return (parts[0] if parts else ""), " ".join(parts[1:])


def _profile(user: User) -> AdminProfileOut:
    first, last = _split_name(user.full_name)
    return AdminProfileOut(id=str(user.id), firstName=first, lastName=last, email=user.email, phone=user.phone)


def _eligibility(user: User, salary_account: Account | None) -> tuple[bool, str | None]:
    if user.kyc_status != "APPROVED":
        return False, "KYC not approved"
    if getattr(user, "closed_at", None) is not None:
        return False, "Account is closed"
    if salary_account is None or user.dva_status != "ACTIVE" or not user.dva_account_number:
        return False, "Salary account not provisioned"
    return True, None


def _mask(account_number: str | None) -> str | None:
    return f"******{account_number[-4:]}" if account_number else None


def _paid_totals(db: Session, user_ids: list[uuid.UUID]) -> dict[uuid.UUID, int]:
    """Confirmed salary received per user (successful SALARY_INFLOW only)."""
    if not user_ids:
        return {}
    rows = db.execute(
        select(Transaction.user_id, func.coalesce(func.sum(Transaction.amount_kobo), 0))
        .where(Transaction.user_id.in_(user_ids), Transaction.kind == SALARY_KIND, Transaction.status == "Success")
        .group_by(Transaction.user_id)
    ).all()
    return {uid: int(total) for uid, total in rows}


def _user_row(user: User, salary_account: Account | None, total_paid_kobo: int = 0) -> AdminUserRow:
    eligible, reason = _eligibility(user, salary_account)
    return AdminUserRow(
        id=str(user.id),
        fullName=user.full_name,
        email=user.email,
        kycStatus=user.kyc_status,
        createdAt=user.created_at.isoformat(),
        salaryAccountNumber=salary_account.account_number if salary_account else None,
        payInEligible=eligible,
        payInIneligibleReason=reason,
        country=user.country,
        kycIdType=user.kyc_id_type,
        bankName=user.dva_bank_name,
        maskedAccountNumber=_mask(salary_account.account_number if salary_account else None),
        totalPaidKobo=total_paid_kobo,
        monthlySalaryKobo=user.monthly_salary_kobo,
        expectedPaydayDay=user.expected_payday_day,
    )


def _txn_out(txn: Transaction, user: User) -> AdminTransactionOut:
    return AdminTransactionOut(
        id=str(txn.id),
        reference=txn.reference,
        providerReference=txn.provider_reference,
        kind=txn.kind,
        status=txn.status,
        amountKobo=txn.amount_kobo,
        userId=str(user.id),
        userName=user.full_name,
        userEmail=user.email,
        note=txn.note,
        destinationLabel=txn.destination_label,
        category=txn.category,
        signedDisplayKobo=txn.signed_display_kobo,
        createdAt=txn.created_at.isoformat(),
    )


def _salary_accounts(db: Session, user_ids: list[uuid.UUID]) -> dict[uuid.UUID, Account]:
    if not user_ids:
        return {}
    rows = db.scalars(
        select(Account).where(Account.user_id.in_(user_ids), Account.account_type == AccountType.SALARY)
    ).all()
    return {a.user_id: a for a in rows}


@router.post("/login", response_model=AdminAuthResponse)
@limiter.limit("5/minute")
def admin_login(payload: LoginRequest, request: Request, db: Session = Depends(get_db)) -> AdminAuthResponse:
    user = db.scalar(select(User).where(User.email == str(payload.email).lower()))
    valid = user is not None and user.role == "ADMIN" and verify_password(payload.password, user.password_hash)
    if not valid:
        # Same response for unknown email, wrong password and non-admin accounts.
        record_audit(
            db,
            "ADMIN_LOGIN_FAILED",
            user.id if user else None,
            entity_type="USER" if user else None,
            entity_id=user.id if user else None,
            ip_address=_ip(request),
        )
        db.commit()
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid admin credentials")
    record_audit(db, "ADMIN_LOGIN", user.id, entity_type="USER", entity_id=user.id, ip_address=_ip(request))
    db.commit()
    return AdminAuthResponse(
        accessToken=issue_access_token(user.id, user.email, user.is_email_verified, user.token_version),
        user=UserResponse(
            id=str(user.id), full_name=user.full_name, email=user.email, is_email_verified=user.is_email_verified
        ),
    )


@router.get("/me", response_model=AdminProfileOut)
def admin_me(admin: User = Depends(require_admin)) -> AdminProfileOut:
    return _profile(admin)


@router.patch("/me", response_model=AdminProfileOut)
def update_admin_me(
    payload: AdminProfileUpdate,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> AdminProfileOut:
    data = payload.model_dump(exclude_unset=True)
    if "firstName" in data or "lastName" in data:
        first, last = _split_name(admin.full_name)
        first = (data.get("firstName") or first).strip()
        last = (data["lastName"] if "lastName" in data and data["lastName"] is not None else last).strip()
        admin.full_name = f"{first} {last}".strip()
    if data.get("phone") is not None:
        phone = data["phone"].strip()
        if phone:
            try:
                phone = normalize_phone(admin.country, phone)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
        admin.phone = phone
    record_audit(
        db,
        "ADMIN_PROFILE_UPDATED",
        admin.id,
        entity_type="USER",
        entity_id=admin.id,
        metadata_json={"fields": sorted(data.keys())},
        ip_address=_ip(request),
    )
    db.commit()
    db.refresh(admin)
    return _profile(admin)


@router.post("/me/change-password", response_model=MessageResponse)
def admin_change_password(
    payload: ChangePasswordRequest,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> MessageResponse:
    if not verify_password(payload.currentPassword, admin.password_hash):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Current password is incorrect")
    if verify_password(payload.newPassword, admin.password_hash):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="New password must be different from your current password")
    admin.password_hash = hash_password(payload.newPassword)
    admin.token_version += 1
    record_audit(
        db, "ADMIN_PASSWORD_CHANGED", admin.id, entity_type="USER", entity_id=admin.id, ip_address=_ip(request)
    )
    db.commit()
    return MessageResponse(message="Password updated")


@router.get("/stats", response_model=AdminStatsOut)
def admin_stats(admin: User = Depends(require_admin), db: Session = Depends(get_db)) -> AdminStatsOut:
    customers = User.role == "USER"
    total = db.scalar(select(func.count()).select_from(User).where(customers)) or 0
    verified = db.scalar(select(func.count()).select_from(User).where(customers, User.kyc_status == "APPROVED")) or 0
    salary = db.scalar(
        select(func.coalesce(func.sum(Transaction.amount_kobo), 0)).where(
            Transaction.kind == SALARY_KIND, Transaction.status == "Success"
        )
    )
    pending = db.scalar(
        select(func.count()).select_from(User).where(customers, User.kyc_status.in_(("IN_PROGRESS", "PENDING_REVIEW")))
    ) or 0
    paid_users = db.scalar(
        select(func.count(func.distinct(Transaction.user_id))).where(
            Transaction.kind == SALARY_KIND, Transaction.status == "Success"
        )
    ) or 0
    return AdminStatsOut(
        pendingVerificationUsers=pending,
        usersPaidCount=paid_users,
        totalUsers=total,
        verifiedUsers=verified,
        unverifiedUsers=total - verified,
        totalSalaryPaidKobo=int(salary or 0),
    )


@router.get("/users", response_model=AdminUserList)
def admin_users(
    search: str | None = Query(default=None, max_length=100),
    kyc: str | None = Query(default=None, max_length=32),
    verified: bool | None = Query(default=None, description="false = users whose KYC is not approved"),
    page: int = Query(default=1, ge=1),
    pageSize: int = Query(default=20, ge=1, le=_MAX_PAGE_SIZE),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> AdminUserList:
    conditions = [User.role == "USER"]
    if search and search.strip():
        like = f"%{search.strip().lower()}%"
        conditions.append(or_(func.lower(User.full_name).like(like), func.lower(User.email).like(like)))
    if kyc:
        conditions.append(User.kyc_status == kyc)
    if verified is False:
        conditions.append(User.kyc_status != "APPROVED")
    total = db.scalar(select(func.count()).select_from(User).where(*conditions)) or 0
    users = db.scalars(
        select(User).where(*conditions).order_by(User.created_at.desc(), User.id).limit(pageSize).offset((page - 1) * pageSize)
    ).all()
    accounts = _salary_accounts(db, [u.id for u in users])
    paid = _paid_totals(db, [u.id for u in users])
    return AdminUserList(
        items=[_user_row(u, accounts.get(u.id), paid.get(u.id, 0)) for u in users], total=total, page=page, pageSize=pageSize
    )


def _rules_for_admin(db: Session, user_id: uuid.UUID) -> list[AdminRuleOut]:
    wallets = {w.id: w.name for w in db.scalars(select(Wallet).where(Wallet.user_id == user_id)).all()}
    bens = {b.id: f"{b.name} ({b.bank_name})" for b in db.scalars(select(Beneficiary).where(Beneficiary.user_id == user_id)).all()}
    out = []
    for r in list_rules_out(db, user_id):  # same order the engine runs them in: priority, then earlier-created
        dest_id = uuid.UUID(r.targetWalletId) if r.targetWalletId else uuid.UUID(r.beneficiaryId)
        label = (wallets if r.destinationType == "WALLET" else bens).get(dest_id, "Deleted destination")
        out.append(AdminRuleOut(id=r.id, name=r.name, priority=r.priority, ruleType=r.ruleType, value=r.value,
                                destinationType=r.destinationType, destinationLabel=label, status=r.status,
                                allocatedThisMonthKobo=r.allocatedThisMonthKobo, createdAt=r.createdAt))
    return out


def _executions_for_admin(db: Session, user_id: uuid.UUID, limit: int = 20, execution_id: uuid.UUID | None = None) -> list[AdminExecutionOut]:
    filters = [SplitExecution.user_id == user_id] + ([SplitExecution.id == execution_id] if execution_id else [])
    runs = db.scalars(
        select(SplitExecution).where(*filters)
        .order_by(SplitExecution.created_at.desc(), SplitExecution.id).limit(limit)
    ).all()
    items_by_run: dict[uuid.UUID, list[SplitExecutionItem]] = {}
    if runs:
        for item in db.scalars(
            select(SplitExecutionItem).where(SplitExecutionItem.execution_id.in_([r.id for r in runs]))
            .order_by(SplitExecutionItem.priority_snapshot, SplitExecutionItem.id)
        ).all():
            items_by_run.setdefault(item.execution_id, []).append(item)
    return [
        AdminExecutionOut(
            id=str(r.id), triggerType=r.trigger_type, payCycle=r.pay_cycle, salaryAmountKobo=r.salary_amount_kobo,
            totalWalletsKobo=r.total_wallets_kobo, totalBeneficiariesKobo=r.total_beneficiaries_kobo,
            remainingKobo=r.remaining_kobo, status=r.status, createdAt=r.created_at.isoformat(),
            items=[
                PlanLineOut(
                    ruleId=str(i.rule_id) if i.rule_id else "", ruleName=i.rule_name_snapshot,
                    destinationType=i.destination_type_snapshot,  # type: ignore[arg-type]
                    destinationLabel=i.destination_label_snapshot, priority=i.priority_snapshot,
                    requestedKobo=i.requested_kobo, actualKobo=i.actual_kobo, status=i.status,
                    reason=i.skip_or_fail_reason, availableKobo=i.available_kobo,
                    transactionId=str(i.transaction_id) if i.transaction_id else None,
                )
                for i in items_by_run.get(r.id, [])
            ],
        )
        for r in runs
    ]


@router.get("/users/{user_id}", response_model=AdminUserDetail)
def admin_user_detail(
    user_id: uuid.UUID,
    request: Request,
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> AdminUserDetail:
    user = db.scalar(select(User).where(User.id == user_id, User.role == "USER"))
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    account = _salary_accounts(db, [user.id]).get(user.id)
    txns = db.scalars(
        select(Transaction)
        .where(Transaction.user_id == user.id, Transaction.kind == SALARY_KIND)
        .order_by(Transaction.created_at.desc())
        .limit(50)
    ).all()
    activity = db.scalars(
        select(Transaction).where(Transaction.user_id == user.id).order_by(Transaction.created_at.desc()).limit(100)
    ).all()
    kyc = db.scalar(
        select(KycVerification).where(KycVerification.user_id == user.id).order_by(KycVerification.created_at.desc())
    )
    record_audit(
        db, "ADMIN_VIEWED_USER", admin.id, entity_type="USER", entity_id=user.id, ip_address=_ip(request)
    )
    db.commit()
    return AdminUserDetail(
        user=_user_row(user, account, _paid_totals(db, [user.id]).get(user.id, 0)),
        phone=user.phone,
        country=user.country,
        employerName=user.employer_name,
        # Identity details are masked: only the document type and last 4 characters.
        kycIdType=user.kyc_id_type,
        kycLast4=user.kyc_last4,
        salaryAccount=AdminSalaryAccountOut(
            accountNumber=account.account_number, balanceKobo=get_account_balance_kobo(db, account.id)
        )
        if account
        else None,
        salaryTransactions=[_txn_out(t, user) for t in txns],
        activity=[_txn_out(t, user) for t in activity],
        kycSubmittedAt=kyc.created_at.isoformat() if kyc else None,
        kycReason=kyc.reason if kyc else None,
        wallets=list_wallets_out(db, user.id),
        beneficiaries=[b.model_dump() for b in list_beneficiaries_out(db, user.id)],
        rules=_rules_for_admin(db, user.id),
        executions=_executions_for_admin(db, user.id),
    )


@router.get("/transactions", response_model=AdminTransactionList)
def admin_transactions(
    search: str | None = Query(default=None, max_length=100),
    status_filter: str | None = Query(default=None, alias="status", max_length=16),
    userId: uuid.UUID | None = None,
    date_from: date | None = Query(default=None, alias="from"),
    date_to: date | None = Query(default=None, alias="to"),
    page: int = Query(default=1, ge=1),
    pageSize: int = Query(default=20, ge=1, le=_MAX_PAGE_SIZE),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
) -> AdminTransactionList:
    """Platform-wide salary transactions (FR-31)."""
    conditions = [Transaction.kind == SALARY_KIND]
    if status_filter:
        conditions.append(Transaction.status == status_filter)
    if userId:
        conditions.append(Transaction.user_id == userId)
    if date_from:
        conditions.append(Transaction.created_at >= datetime.combine(date_from, time.min, tzinfo=timezone.utc))
    if date_to:
        conditions.append(Transaction.created_at <= datetime.combine(date_to, time.max, tzinfo=timezone.utc))
    if search and search.strip():
        like = f"%{search.strip().lower()}%"
        conditions.append(
            or_(
                func.lower(Transaction.reference).like(like),
                func.lower(User.email).like(like),
                func.lower(User.full_name).like(like),
            )
        )
    base = select(Transaction, User).join(User, User.id == Transaction.user_id).where(*conditions)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = db.execute(
        base.order_by(Transaction.created_at.desc(), Transaction.id).limit(pageSize).offset((page - 1) * pageSize)
    ).all()
    return AdminTransactionList(
        items=[_txn_out(t, u) for t, u in rows], total=total, page=page, pageSize=pageSize
    )
