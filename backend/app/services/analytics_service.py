"""Monthly cash flow (FR-21): real salary in vs. allocations out, with internal moves kept out of 'income'."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.payment import Transaction
from app.models.rule import SplitExecution
from app.schemas.ledger import CashFlowMonth, CashFlowOut, CashFlowTotals
from app.services.split_service import current_pay_cycle, pay_cycle_bounds, pay_cycle_key, previous_pay_cycle

_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def month_keys(count: int) -> list[str]:
    """The last `count` pay-cycle months, oldest first, ending with the current one."""
    keys = [current_pay_cycle()]
    while len(keys) < count:
        keys.append(previous_pay_cycle(keys[-1]))
    return list(reversed(keys))


def label(key: str) -> str:
    return f"{_MONTHS[int(key[5:7]) - 1]} {key[2:4]}"


def cash_flow(db: Session, user_id: uuid.UUID, range_code: str) -> CashFlowOut:
    keys = month_keys(6 if range_code == "6M" else 12)
    start = pay_cycle_bounds(keys[0])[0]
    buckets = {k: dict(salary=0, wallets=0, bens=0, pending=0, back=0) for k in keys}
    payments = 0
    rows = db.execute(
        select(Transaction.created_at, Transaction.kind, Transaction.status, Transaction.amount_kobo)
        .where(Transaction.user_id == user_id, Transaction.created_at >= start)
    ).all()
    for created_at, kind, status, amount in rows:
        key = pay_cycle_key(created_at if created_at.tzinfo else created_at.replace(tzinfo=timezone.utc))
        b = buckets.get(key)
        if b is None:
            continue
        if kind == "SALARY_INFLOW" and status == "Success":
            b["salary"] += amount
            payments += 1
        elif kind == "WALLET_SPLIT" and status == "Success":
            b["wallets"] += amount
        elif kind == "BENEFICIARY_PAYOUT" and status == "Success":
            b["bens"] += amount
        elif kind == "BENEFICIARY_PAYOUT" and status == "Pending":
            b["pending"] += amount  # held, not yet delivered: never counted as sent
        elif kind == "WALLET_TO_SALARY" and status == "Success":
            b["back"] += amount  # internal movement: not new income

    months = [CashFlowMonth(month=k, label=label(k), salaryReceivedKobo=b["salary"], toWalletsKobo=b["wallets"],
                            toBeneficiariesKobo=b["bens"], pendingToBeneficiariesKobo=b["pending"], movedBackToSalaryKobo=b["back"])
              for k, b in buckets.items()]
    statuses = db.scalars(select(SplitExecution.status).where(SplitExecution.user_id == user_id, SplitExecution.created_at >= start)).all()
    totals = CashFlowTotals(
        salaryReceivedKobo=sum(m.salaryReceivedKobo for m in months),
        distributedKobo=sum(m.toWalletsKobo + m.toBeneficiariesKobo for m in months),
        pendingKobo=sum(m.pendingToBeneficiariesKobo for m in months),
        paymentsReceived=payments, runsTotal=len(statuses), runsSuccessful=sum(1 for s in statuses if s == "Successful"),
    )
    return CashFlowOut(range=range_code, months=months, totals=totals)
