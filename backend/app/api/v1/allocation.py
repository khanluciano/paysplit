"""Salary pay-in (sandbox) and split preview / run / history (Stories 9-10)."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_verified_user, require_verified_kyc
from app.core.config import get_settings, sandbox_endpoints_enabled
from app.core.rate_limit import limiter
from app.models.rule import SplitExecution, SplitExecutionItem, SplitExecutionSource
from app.models.user import User
from app.schemas.rule import (
    ExecutionDetailOut,
    ExecutionList,
    ExecutionOut,
    PlanLineOut,
    PreviewOut,
    RunResponse,
)
from app.schemas.webhook import AutoSplitOut, SimulatePayInRequest, SimulatePayInResponse
from app.services import split_service, transfer_service
from app.services.salary_service import record_salary_inflow, sandbox_ledger_reference, send_salary_email, wants_salary_email

router = APIRouter(tags=["pay-in", "allocations"])


def _split_email_task(background_tasks: BackgroundTasks, user: User, execution: SplitExecution | None) -> None:
    if execution is not None and (user.notification_prefs or {}).get("email", {}).get("splitCompleted", True):
        background_tasks.add_task(
            split_service.send_split_email, user.email, execution.status,
            execution.total_wallets_kobo + execution.total_beneficiaries_kobo, execution.remaining_kobo,
        )


@router.post("/pay-in/simulate", response_model=SimulatePayInResponse)
@limiter.limit("10/minute")
def simulate_pay_in(
    payload: SimulatePayInRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", min_length=1, max_length=40),
    user: User = Depends(require_verified_kyc),
    db: Session = Depends(get_db),
) -> SimulatePayInResponse:
    """Sandbox only: credit the caller's salary account through the same code the Paystack webhook uses."""
    if not sandbox_endpoints_enabled(get_settings()):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found")

    reference = sandbox_ledger_reference(user.id, idempotency_key or str(uuid.uuid4()))
    result = record_salary_inflow(
        db, user=user, amount_kobo=payload.amountKobo, ledger_reference=reference, source="SANDBOX"
    )
    auto = None
    if result.status == "posted":
        if wants_salary_email(user):
            background_tasks.add_task(send_salary_email, user.email, payload.amountKobo, True)
        run = split_service.auto_split_after_credit(db, user, result.transaction_id)  # same hook as the webhook
        if run is not None:
            auto = AutoSplitOut(executionId=str(run.execution_id) if run.execution_id else None, status=run.execution_status, result=run.status)
            if run.status == "executed":
                _split_email_task(background_tasks, user, db.get(SplitExecution, run.execution_id))
                background_tasks.add_task(transfer_service.dispatch_payouts_in_background, db.get_bind(), user.id)
    return SimulatePayInResponse(
        transactionId=str(result.transaction_id) if result.transaction_id else "",
        reference=result.reference,
        amountKobo=payload.amountKobo,
        salaryBalanceKobo=result.salary_balance_kobo,
        source="SANDBOX",
        duplicate=result.status == "duplicate",
        autoSplit=auto,
    )


# ------------------------------------------------------------------ Story 10
def _lines_out(plan: split_service.Plan) -> list[PlanLineOut]:
    return [
        PlanLineOut(
            ruleId=str(l.rule_id), ruleName=l.rule_name, destinationType=l.destination_type,  # type: ignore[arg-type]
            destinationLabel=l.destination_label, priority=l.priority, requestedKobo=l.requested_kobo,
            actualKobo=l.actual_kobo, status=l.status, reason=l.reason, availableKobo=l.available_kobo,
        )
        for l in plan.lines
    ]


@router.get("/allocations/preview", response_model=PreviewOut)
def preview_split(
    amountKobo: int | None = Query(default=None, gt=0, le=10_000_000_000, description="What-if base amount; default = your unsplit salary"),
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> PreviewOut:
    """What a run would do right now. Reads only; no balances change."""
    plan, rules, payments = split_service.build_plan(db, user, base_override_kobo=amountKobo)
    return PreviewOut(
        baseKobo=plan.base_kobo, availableKobo=plan.available_kobo, lines=_lines_out(plan),
        totalAllocatedKobo=plan.total_allocated_kobo, remainingKobo=plan.remaining_kobo,
        unsplitPaymentCount=plan.unsplit_payment_count,
        canRun=user.kyc_status == "APPROVED" and bool(rules) and plan.available_kobo > 0,
        notes=plan.notes,
    )


@router.post("/allocations/run", response_model=RunResponse)
@limiter.limit("10/minute")
def run_split_now(
    request: Request,
    background_tasks: BackgroundTasks,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", min_length=1, max_length=40),
    user: User = Depends(require_verified_kyc),
    db: Session = Depends(get_db),
) -> RunResponse:
    """Run Now: split all currently unsplit salary money. Needs approved KYC (403 otherwise)."""
    result = split_service.run_split(
        db, user, trigger="MANUAL", source_reference=f"manual:{user.id}:{idempotency_key or uuid.uuid4()}"
    )
    if result.status == "nothing_to_split":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=result.detail or "Nothing to split")
    if result.status == "no_active_rules":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Activate at least one split rule first")
    if result.status == "executed":
        _split_email_task(background_tasks, user, db.get(SplitExecution, result.execution_id))
        background_tasks.add_task(transfer_service.dispatch_payouts_in_background, db.get_bind(), user.id)
    return RunResponse(
        result=result.status, executionId=str(result.execution_id) if result.execution_id else None, status=result.execution_status
    )


def _execution_out(e: SplitExecution) -> ExecutionOut:
    return ExecutionOut(
        id=str(e.id), triggerType=e.trigger_type, payCycle=e.pay_cycle, salaryAmountKobo=e.salary_amount_kobo,
        totalWalletsKobo=e.total_wallets_kobo, totalBeneficiariesKobo=e.total_beneficiaries_kobo,
        remainingKobo=e.remaining_kobo, status=e.status, createdAt=e.created_at.isoformat(),
    )


@router.get("/allocations/history", response_model=ExecutionList)
def split_history(
    page: int = Query(default=1, ge=1),
    pageSize: int = Query(default=20, ge=1, le=100),
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> ExecutionList:
    total = db.scalar(select(func.count()).select_from(SplitExecution).where(SplitExecution.user_id == user.id)) or 0
    rows = db.scalars(
        select(SplitExecution).where(SplitExecution.user_id == user.id)
        .order_by(SplitExecution.created_at.desc(), SplitExecution.id).limit(pageSize).offset((page - 1) * pageSize)
    ).all()
    return ExecutionList(items=[_execution_out(e) for e in rows], total=total, page=page, pageSize=pageSize)


@router.get("/allocations/history/{execution_id}", response_model=ExecutionDetailOut)
def split_history_detail(
    execution_id: uuid.UUID, user: User = Depends(get_verified_user), db: Session = Depends(get_db)
) -> ExecutionDetailOut:
    e = db.scalar(select(SplitExecution).where(SplitExecution.id == execution_id, SplitExecution.user_id == user.id))
    if e is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Run not found")
    items = db.scalars(
        select(SplitExecutionItem).where(SplitExecutionItem.execution_id == e.id).order_by(SplitExecutionItem.priority_snapshot, SplitExecutionItem.id)
    ).all()
    sources = db.scalars(select(SplitExecutionSource.transaction_id).where(SplitExecutionSource.execution_id == e.id)).all()
    # Everything below is the snapshot taken at run time, so it stays correct if rules/destinations change later.
    return ExecutionDetailOut(
        **_execution_out(e).model_dump(),
        items=[
            PlanLineOut(
                ruleId=str(i.rule_id) if i.rule_id else "", ruleName=i.rule_name_snapshot,
                destinationType=i.destination_type_snapshot,  # type: ignore[arg-type]
                destinationLabel=i.destination_label_snapshot, priority=i.priority_snapshot,
                requestedKobo=i.requested_kobo, actualKobo=i.actual_kobo, status=i.status, reason=i.skip_or_fail_reason,
                availableKobo=i.available_kobo, transactionId=str(i.transaction_id) if i.transaction_id else None,
            )
            for i in items
        ],
        sourcePaymentIds=[str(t) for t in sources],
    )
