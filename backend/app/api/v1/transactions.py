"""Transaction history, receipts, statements and analytics (Story 12)."""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_verified_user
from app.core.audit import record_audit
from app.core.rate_limit import limiter
from app.models.payment import Transaction
from app.models.user import User
from app.schemas.ledger import CashFlowOut, TransactionDetailOut, TransactionList, TransactionOut
from app.services import analytics_service, statement_service
from app.services.receipt_service import build_receipt_pdf, receipt_filename
from app.services.transaction_service import (
    KINDS,
    LAGOS,
    STATUSES,
    query_transactions,
    transaction_detail,
    transaction_to_dict,
)

router = APIRouter(tags=["transactions"])


def _owned(db: Session, user: User, transaction_id: uuid.UUID) -> Transaction:
    t = db.scalar(select(Transaction).where(Transaction.id == transaction_id, Transaction.user_id == user.id))
    if t is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Transaction not found")
    return t


@router.get("/transactions", response_model=TransactionList)
def list_transactions(
    kind: str | None = Query(default=None, description="One or more kinds, comma-separated"),
    status_filter: str | None = Query(default=None, alias="status"),
    walletId: uuid.UUID | None = None,
    beneficiaryId: uuid.UUID | None = None,
    date_from: date | None = Query(default=None, alias="from"),
    date_to: date | None = Query(default=None, alias="to"),
    q: str | None = Query(default=None, max_length=100),
    page: int = Query(default=1, ge=1),
    pageSize: int = Query(default=20, ge=1, le=100),
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> TransactionList:
    kinds = {k.strip().upper() for k in kind.split(",") if k.strip()} if kind else None
    if kinds and not kinds <= KINDS:
        raise HTTPException(status_code=422, detail=f"kind must be among {sorted(KINDS)}")
    if status_filter and status_filter not in STATUSES:
        raise HTTPException(status_code=422, detail=f"status must be one of {sorted(STATUSES)}")
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=422, detail="'from' must not be after 'to'")
    rows, total = query_transactions(
        db, user.id, kinds=kinds, status=status_filter, wallet_id=walletId, beneficiary_id=beneficiaryId,
        date_from=date_from, date_to=date_to, q=q, page=page, page_size=pageSize,
    )
    return TransactionList(items=[TransactionOut(**transaction_to_dict(t)) for t in rows], total=total, page=page, pageSize=pageSize)


@router.get("/transactions/{transaction_id}", response_model=TransactionDetailOut)
def get_transaction(transaction_id: uuid.UUID, user: User = Depends(get_verified_user), db: Session = Depends(get_db)) -> TransactionDetailOut:
    return TransactionDetailOut(**transaction_detail(db, _owned(db, user, transaction_id)))


@router.get("/transactions/{transaction_id}/receipt.pdf")
@limiter.limit("30/minute")
def download_receipt(
    transaction_id: uuid.UUID, request: Request, user: User = Depends(get_verified_user), db: Session = Depends(get_db)
) -> Response:
    t = _owned(db, user, transaction_id)
    if t.status != "Success":
        # Pending / failed / skipped money movements have no receipt: it must reflect a completed, recorded transfer.
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="A receipt is only available for successful transactions")
    pdf = build_receipt_pdf(transaction_detail(db, t), user.full_name)
    return Response(content=pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{receipt_filename(t.reference)}"', "Cache-Control": "no-store"})


@router.get("/statements/export")
@limiter.limit("10/minute")
def export_statement(
    request: Request,
    format: str = Query(default="csv", pattern="^(csv|pdf)$"),
    date_from: date | None = Query(default=None, alias="from"),
    date_to: date | None = Query(default=None, alias="to"),
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> Response:
    today = datetime.now(LAGOS).date()
    date_to = date_to or today
    date_from = date_from or date_to.replace(day=1)
    if date_from > date_to:
        raise HTTPException(status_code=422, detail="'from' must not be after 'to'")
    if (date_to - date_from) > timedelta(days=statement_service.MAX_SPAN_DAYS):
        raise HTTPException(status_code=422, detail="Choose a period of at most one year")
    try:
        st = statement_service.build_statement(db, user, date_from, date_to)
    except statement_service.StatementTooLarge:
        raise HTTPException(status_code=413, detail="Too many entries for one statement; choose a shorter period") from None
    except statement_service.StatementMismatch:
        raise HTTPException(status_code=500, detail="The statement could not be reconciled with the ledger") from None
    record_audit(db, "STATEMENT_EXPORTED", user.id, entity_type="USER", entity_id=user.id,
                 metadata_json={"format": format, "from": date_from.isoformat(), "to": date_to.isoformat()},
                 ip_address=request.client.host if request.client else None)
    db.commit()
    name = f"paysplit-statement-{date_from.isoformat()}-to-{date_to.isoformat()}"
    if format == "pdf":
        body, media = statement_service.statement_pdf(st), "application/pdf"
    else:
        body, media = statement_service.statement_csv(st), "text/csv; charset=utf-8"
    return Response(content=body, media_type=media,
                    headers={"Content-Disposition": f'attachment; filename="{name}.{format}"', "Cache-Control": "no-store"})


@router.get("/analytics/cash-flow", response_model=CashFlowOut)
def cash_flow(
    range: str = Query(default="6M", pattern="^(6M|12M)$"),
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> CashFlowOut:
    return analytics_service.cash_flow(db, user.id, range)
