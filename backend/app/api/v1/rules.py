from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_verified_user
from app.core.audit import record_audit
from app.models.payment import Beneficiary, Wallet
from app.models.rule import SplitRule
from app.models.user import User
from app.services.split_service import allocated_this_month
from app.schemas.rule import ReorderRequest, RuleCreate, RuleOut, RuleUpdate, check_value

router = APIRouter(prefix="/rules", tags=["rules"])

_MAX_PRIORITY = 10
_DUPLICATE = "This destination already has a split rule. Edit that rule instead."


def _ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def rule_to_out(rule: SplitRule, allocated_kobo: int = 0) -> RuleOut:
    return RuleOut(
        id=str(rule.id),
        name=rule.name,
        priority=rule.priority,
        ruleType=rule.rule_type,  # type: ignore[arg-type]
        value=rule.value,
        destinationType=rule.destination_type,  # type: ignore[arg-type]
        targetWalletId=str(rule.target_wallet_id) if rule.target_wallet_id else None,
        beneficiaryId=str(rule.beneficiary_id) if rule.beneficiary_id else None,
        status=rule.status,  # type: ignore[arg-type]
        allocatedThisMonthKobo=allocated_kobo,
        createdAt=rule.created_at.isoformat(),
        updatedAt=rule.updated_at.isoformat(),
    )


def list_rules_out(db: Session, user_id: uuid.UUID, status_filter: str | None = None) -> list[RuleOut]:
    stmt = select(SplitRule).where(SplitRule.user_id == user_id)
    if status_filter:
        stmt = stmt.where(SplitRule.status == status_filter)
    # Same order the allocation engine executes in: priority, then earlier-created first.
    rows = db.scalars(stmt.order_by(SplitRule.priority.asc(), SplitRule.created_at.asc(), SplitRule.id.asc())).all()
    allocated = allocated_this_month(db, user_id)
    return [rule_to_out(r, allocated.get(r.id, 0)) for r in rows]


def _get_owned_rule(db: Session, user: User, rule_id: uuid.UUID) -> SplitRule:
    rule = db.scalar(select(SplitRule).where(SplitRule.id == rule_id, SplitRule.user_id == user.id))
    if rule is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Rule not found")
    return rule


def _require_kyc_to_activate(user: User) -> None:
    # PRD FR-06: drafts/paused rules may be configured before KYC; activating one may not.
    if user.kyc_status != "APPROVED":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Complete identity verification before activating a split rule",
        )


def _commit_or_409(db: Session) -> None:
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        # A concurrent request won the race for the same destination; the DB constraint decided.
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_DUPLICATE) from None


@router.get("", response_model=list[RuleOut])
def list_rules(
    status_filter: str | None = Query(default=None, alias="status", pattern="^(ACTIVE|PAUSED|DRAFT)$"),
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> list[RuleOut]:
    return list_rules_out(db, user.id, status_filter)


@router.post("", response_model=RuleOut, status_code=status.HTTP_201_CREATED)
def create_rule(
    payload: RuleCreate,
    request: Request,
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> RuleOut:
    if payload.destinationType == "WALLET":
        destination = db.scalar(select(Wallet.id).where(Wallet.id == payload.targetWalletId, Wallet.user_id == user.id))
        clash = SplitRule.target_wallet_id == payload.targetWalletId
    else:
        destination = db.scalar(
            select(Beneficiary.id).where(Beneficiary.id == payload.beneficiaryId, Beneficiary.user_id == user.id)
        )
        clash = SplitRule.beneficiary_id == payload.beneficiaryId
    if destination is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Destination not found")
    if payload.status == "ACTIVE":
        _require_kyc_to_activate(user)
    if db.scalar(select(SplitRule.id).where(clash)) is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_DUPLICATE)

    rule = SplitRule(
        user_id=user.id,
        name=payload.name,
        priority=payload.priority,
        rule_type=payload.ruleType,
        value=payload.value,
        destination_type=payload.destinationType,
        target_wallet_id=payload.targetWalletId,
        beneficiary_id=payload.beneficiaryId,
        status=payload.status,
    )
    db.add(rule)
    try:
        # The unique constraint can fire at the flush OR the commit when two requests race for the same destination;
        # either way the loser must get a clean 409, never a 500.
        db.flush()
        record_audit(
            db, "RULE_CREATED", user.id, entity_type="RULE", entity_id=rule.id,
            metadata_json={"destinationType": rule.destination_type, "status": rule.status}, ip_address=_ip(request),
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_DUPLICATE) from None
    db.refresh(rule)
    return rule_to_out(rule)


# Declared before "/{rule_id}" routes so "reorder" is never read as an id.
@router.put("/reorder", response_model=list[RuleOut])
def reorder_rules(
    payload: ReorderRequest,
    request: Request,
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> list[RuleOut]:
    """Take the complete list of the user's rule ids in the desired order; assign priorities 1..n."""
    rules = {r.id: r for r in db.scalars(select(SplitRule).where(SplitRule.user_id == user.id)).all()}
    ids = payload.ruleIds
    if len(set(ids)) != len(ids):
        raise HTTPException(status_code=422, detail="ruleIds must not contain duplicates")
    if set(ids) != set(rules):
        raise HTTPException(status_code=422, detail="ruleIds must list every one of your rules exactly once")
    for position, rule_id in enumerate(ids, start=1):
        # More than 10 rules: the extras share priority 10 and fall back to created-at order.
        rules[rule_id].priority = min(position, _MAX_PRIORITY)
    record_audit(
        db, "RULES_REORDERED", user.id, entity_type="RULE",
        metadata_json={"order": [str(i) for i in ids]}, ip_address=_ip(request),
    )
    db.commit()
    return list_rules_out(db, user.id)


@router.patch("/{rule_id}", response_model=RuleOut)
def update_rule(
    rule_id: uuid.UUID,
    payload: RuleUpdate,
    request: Request,
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> RuleOut:
    rule = _get_owned_rule(db, user, rule_id)
    changes = payload.model_dump(exclude_unset=True)
    for field, value in changes.items():
        if value is None:
            raise HTTPException(status_code=422, detail=f"{field} cannot be null")

    new_type = changes.get("ruleType", rule.rule_type)
    new_value = changes.get("value", rule.value)
    if "ruleType" in changes or "value" in changes:
        try:
            check_value(new_type, new_value)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
    if changes.get("status") == "ACTIVE" and rule.status != "ACTIVE":
        _require_kyc_to_activate(user)

    rule.rule_type, rule.value = new_type, new_value
    for field, attr in (("name", "name"), ("priority", "priority"), ("status", "status")):
        if field in changes:
            setattr(rule, attr, changes[field])
    record_audit(
        db, "RULE_UPDATED", user.id, entity_type="RULE", entity_id=rule.id,
        metadata_json={"fields": sorted(changes.keys())}, ip_address=_ip(request),
    )
    _commit_or_409(db)
    db.refresh(rule)
    return rule_to_out(rule)


@router.delete("/{rule_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_rule(
    rule_id: uuid.UUID,
    request: Request,
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> Response:
    rule = _get_owned_rule(db, user, rule_id)
    name = rule.name
    db.delete(rule)  # only the instruction goes; transactions and (Story 10) execution history stay
    record_audit(
        db, "RULE_DELETED", user.id, entity_type="RULE", entity_id=rule_id,
        metadata_json={"name": name}, ip_address=_ip(request),
    )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
