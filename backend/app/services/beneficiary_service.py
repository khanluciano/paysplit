from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.payment import Beneficiary
from app.schemas.ledger import BeneficiaryOut


def mask_account(account_number: str) -> str:
    return f"******{account_number[-4:]}"


def beneficiary_to_out(b: Beneficiary) -> BeneficiaryOut:
    return BeneficiaryOut(
        id=str(b.id),
        name=b.name,
        category=b.category,
        bankName=b.bank_name,
        bankCode=b.bank_code,
        accountNumber=mask_account(b.account_number),
        accountName=b.account_name,
        narration=b.narration,
        status=b.status,  # type: ignore[arg-type]
        createdAt=b.created_at.isoformat(),
    )


def list_beneficiaries_out(db: Session, user_id: uuid.UUID, status: str | None = None) -> list[BeneficiaryOut]:
    stmt = select(Beneficiary).where(Beneficiary.user_id == user_id)
    if status:
        stmt = stmt.where(Beneficiary.status == status)
    rows = db.scalars(stmt.order_by(Beneficiary.created_at.asc(), Beneficiary.id.asc())).all()
    return [beneficiary_to_out(b) for b in rows]
