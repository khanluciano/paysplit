from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response, status
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_verified_user, require_verified_kyc
from app.core.audit import record_audit
from app.models.ledger import Account, AccountType
from app.core.rate_limit import limiter
from app.models.payment import Beneficiary, Transaction, Wallet
from app.models.rule import SplitRule
from app.models.user import User
from app.providers.paystack import AccountLookupError, BankDirectory, ProviderError, get_bank_directory
from app.schemas.ledger import (
    BankOut,
    BeneficiaryCreate,
    BeneficiaryOut,
    BeneficiaryUpdate,
    ResolveAccountOut,
    MoveToSalaryRequest,
    MoveToSalaryResponse,
    WalletCreateRequest,
    WalletOut,
    WalletUpdateRequest,
)
from app.services.ledger_service import (
    DuplicateJournalEntryError,
    LedgerPosting,
    get_account_balance_kobo,
    post_journal_entry,
)
from app.services.beneficiary_service import beneficiary_to_out, list_beneficiaries_out
from app.services.wallet_service import (
    list_wallets_out,
    new_wallet_account_number,
    single_wallet_out,
)

router = APIRouter(tags=["wallets"])


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _get_owned_wallet(db: Session, user: User, wallet_id: uuid.UUID) -> Wallet:
    # Someone else's wallet looks exactly like a missing one (404, not 403).
    wallet = db.scalar(select(Wallet).where(Wallet.id == wallet_id, Wallet.user_id == user.id))
    if wallet is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Wallet not found")
    return wallet


def _lock_account(db: Session, account_id: uuid.UUID) -> Account:
    """SELECT ... FOR UPDATE so concurrent requests cannot spend the same balance twice."""
    return db.execute(select(Account).where(Account.id == account_id).with_for_update()).scalar_one()


@router.get("/wallets", response_model=list[WalletOut])
def list_wallets(user: User = Depends(get_verified_user), db: Session = Depends(get_db)) -> list[WalletOut]:
    return list_wallets_out(db, user.id)


@router.post("/wallets", response_model=WalletOut, status_code=status.HTTP_201_CREATED)
def create_wallet(
    payload: WalletCreateRequest,
    request: Request,
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> WalletOut:
    account = Account(
        user_id=user.id,
        account_type=AccountType.SAVINGS_WALLET,
        account_number=new_wallet_account_number(),
        currency="NGN",
    )
    db.add(account)
    db.flush()
    wallet = Wallet(
        user_id=user.id,
        account_id=account.id,
        name=payload.name,
        category=payload.category,
        target_kobo=payload.targetKobo,
        description=payload.description,
        color=payload.color,
    )
    db.add(wallet)
    db.flush()
    record_audit(
        db,
        "WALLET_CREATED",
        user.id,
        entity_type="WALLET",
        entity_id=wallet.id,
        metadata_json={"name": wallet.name},
        ip_address=_client_ip(request),
    )
    db.commit()
    db.refresh(wallet)
    return single_wallet_out(db, wallet)


@router.patch("/wallets/{wallet_id}", response_model=WalletOut)
def update_wallet(
    wallet_id: uuid.UUID,
    payload: WalletUpdateRequest,
    request: Request,
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> WalletOut:
    wallet = _get_owned_wallet(db, user, wallet_id)
    changes = payload.model_dump(exclude_unset=True)
    # Only targetKobo may be set to null (meaning "no target").
    for field in ("name", "category", "description", "color"):
        if field in changes and changes[field] is None:
            raise HTTPException(
                status_code=422, detail=f"{field} cannot be null"
            )
    if "targetKobo" in changes:
        wallet.target_kobo = changes.pop("targetKobo")
    for field, value in changes.items():
        setattr(wallet, field, value)
    record_audit(
        db,
        "WALLET_UPDATED",
        user.id,
        entity_type="WALLET",
        entity_id=wallet.id,
        metadata_json={"fields": sorted(payload.model_dump(exclude_unset=True).keys())},
        ip_address=_client_ip(request),
    )
    db.commit()
    db.refresh(wallet)
    return single_wallet_out(db, wallet)


@router.delete("/wallets/{wallet_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_wallet(
    wallet_id: uuid.UUID,
    request: Request,
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> Response:
    wallet = _get_owned_wallet(db, user, wallet_id)
    _lock_account(db, wallet.account_id)
    balance = get_account_balance_kobo(db, wallet.account_id)
    if balance > 0:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Move this wallet's balance back to your salary account before deleting it",
        )
    wallet_name = wallet.name
    # Keep history: transactions stay (with their label), the ledger account stays.
    db.execute(update(Transaction).where(Transaction.wallet_id == wallet.id).values(wallet_id=None))
    db.execute(delete(SplitRule).where(SplitRule.target_wallet_id == wallet.id))  # its rule goes with it
    db.delete(wallet)
    record_audit(
        db,
        "WALLET_DELETED",
        user.id,
        entity_type="WALLET",
        entity_id=wallet_id,
        metadata_json={"name": wallet_name},
        ip_address=_client_ip(request),
    )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/wallets/{wallet_id}/move-to-salary", response_model=MoveToSalaryResponse)
def move_to_salary(
    wallet_id: uuid.UUID,
    payload: MoveToSalaryRequest,
    request: Request,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", min_length=1, max_length=60),
    user: User = Depends(require_verified_kyc),
    db: Session = Depends(get_db),
) -> MoveToSalaryResponse:
    wallet = _get_owned_wallet(db, user, wallet_id)
    salary = db.scalar(
        select(Account).where(Account.user_id == user.id, Account.account_type == AccountType.SALARY)
    )
    if salary is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Salary account not found")

    reference = f"wtm:{wallet.id}:{idempotency_key}" if idempotency_key else f"wtm:{wallet.id}:{uuid.uuid4()}"

    def build_response(txn: Transaction) -> MoveToSalaryResponse:
        return MoveToSalaryResponse(
            transactionId=str(txn.id),
            reference=txn.reference,
            amountKobo=txn.amount_kobo,
            wallet=single_wallet_out(db, wallet),
            salaryBalanceKobo=get_account_balance_kobo(db, salary.id),
        )

    _lock_account(db, wallet.account_id)

    if idempotency_key:
        existing = db.scalar(select(Transaction).where(Transaction.reference == reference))
        if existing is not None:
            db.rollback()
            return build_response(existing)

    balance = get_account_balance_kobo(db, wallet.account_id)
    if payload.amountKobo > balance:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Amount exceeds wallet balance ({balance} kobo available)",
        )

    try:
        entry = post_journal_entry(
            db,
            reference=reference,
            description=f"Move from wallet '{wallet.name}' to salary",
            postings=[
                LedgerPosting(account_id=wallet.account_id, entry_type="DEBIT", amount_kobo=payload.amountKobo),
                LedgerPosting(account_id=salary.id, entry_type="CREDIT", amount_kobo=payload.amountKobo),
            ],
        )
        txn = Transaction(
            user_id=user.id,
            journal_entry_id=entry.id,
            reference=reference,
            kind="WALLET_TO_SALARY",
            destination_label=wallet.name,
            category=wallet.category,
            wallet_id=wallet.id,
            status="Success",
            amount_kobo=payload.amountKobo,
            signed_display_kobo=payload.amountKobo,
            note=f"Moved from {wallet.name} to salary",
        )
        db.add(txn)
        record_audit(
            db,
            "WALLET_MOVED_TO_SALARY",
            user.id,
            entity_type="WALLET",
            entity_id=wallet.id,
            metadata_json={"amountKobo": payload.amountKobo, "reference": reference},
            ip_address=_client_ip(request),
        )
        db.commit()
    except (DuplicateJournalEntryError, IntegrityError):
        db.rollback()
        existing = db.scalar(select(Transaction).where(Transaction.reference == reference))
        if existing is None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Duplicate request") from None
        return build_response(existing)

    db.refresh(txn)
    return build_response(txn)


# ---------------------------------------------------------------- beneficiaries (Story 7)
# No KYC gate here: PRD FR-06 lets users configure beneficiaries before verification.


def _get_owned_beneficiary(db: Session, user: User, beneficiary_id: uuid.UUID) -> Beneficiary:
    row = db.scalar(select(Beneficiary).where(Beneficiary.id == beneficiary_id, Beneficiary.user_id == user.id))
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Beneficiary not found")
    return row


def _resolve_or_http(directory: BankDirectory, account_number: str, bank_code: str) -> str:
    try:
        return directory.resolve_account(account_number, bank_code)
    except AccountLookupError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ProviderError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc


def _duplicate_exists(db: Session, user: User, bank_code: str, account_number: str, exclude: uuid.UUID | None = None) -> bool:
    stmt = select(Beneficiary.id).where(
        Beneficiary.user_id == user.id, Beneficiary.bank_code == bank_code, Beneficiary.account_number == account_number
    )
    if exclude is not None:
        stmt = stmt.where(Beneficiary.id != exclude)
    return db.scalar(stmt) is not None


@router.get("/banks", response_model=list[BankOut])
@limiter.limit("30/minute")
def list_banks(
    request: Request,
    user: User = Depends(get_verified_user),
    directory: BankDirectory = Depends(get_bank_directory),
) -> list[BankOut]:
    try:
        return [BankOut(name=b.name, code=b.code) for b in directory.list_banks()]
    except ProviderError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc


@router.get("/banks/resolve", response_model=ResolveAccountOut)
@limiter.limit("20/minute")
def resolve_bank_account(
    request: Request,
    accountNumber: str = Query(pattern=r"^\d{10}$"),
    bankCode: str = Query(min_length=1, max_length=16),
    user: User = Depends(get_verified_user),
    directory: BankDirectory = Depends(get_bank_directory),
) -> ResolveAccountOut:
    """The 'confirm the account name before saving' step (FR-12)."""
    return ResolveAccountOut(accountName=_resolve_or_http(directory, accountNumber, bankCode))


@router.get("/beneficiaries", response_model=list[BeneficiaryOut])
def list_beneficiaries(
    status_filter: str | None = Query(default=None, alias="status", pattern="^(ACTIVE|PAUSED)$"),
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> list[BeneficiaryOut]:
    return list_beneficiaries_out(db, user.id, status_filter)


@router.post("/beneficiaries", response_model=BeneficiaryOut, status_code=status.HTTP_201_CREATED)
def create_beneficiary(
    payload: BeneficiaryCreate,
    request: Request,
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
    directory: BankDirectory = Depends(get_bank_directory),
) -> BeneficiaryOut:
    if _duplicate_exists(db, user, payload.bankCode, payload.accountNumber):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This beneficiary is already saved")
    account_name = _resolve_or_http(directory, payload.accountNumber, payload.bankCode)
    row = Beneficiary(
        user_id=user.id,
        name=payload.name,
        category=payload.category,
        bank_name=payload.bankName,
        bank_code=payload.bankCode,
        account_number=payload.accountNumber,
        account_name=account_name,
        narration=payload.narration.strip(),
    )
    db.add(row)
    try:
        db.flush()  # a concurrent duplicate can violate the unique constraint here, not only at commit
        record_audit(
            db, "BENEFICIARY_CREATED", user.id, entity_type="BENEFICIARY", entity_id=row.id,
            metadata_json={"bankCode": row.bank_code}, ip_address=_client_ip(request),
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This beneficiary is already saved") from None
    db.refresh(row)
    return beneficiary_to_out(row)


@router.get("/beneficiaries/{beneficiary_id}", response_model=BeneficiaryOut)
def get_beneficiary(
    beneficiary_id: uuid.UUID, user: User = Depends(get_verified_user), db: Session = Depends(get_db)
) -> BeneficiaryOut:
    return beneficiary_to_out(_get_owned_beneficiary(db, user, beneficiary_id))


@router.patch("/beneficiaries/{beneficiary_id}", response_model=BeneficiaryOut)
def update_beneficiary(
    beneficiary_id: uuid.UUID,
    payload: BeneficiaryUpdate,
    request: Request,
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
    directory: BankDirectory = Depends(get_bank_directory),
) -> BeneficiaryOut:
    row = _get_owned_beneficiary(db, user, beneficiary_id)
    changes = payload.model_dump(exclude_unset=True)
    for field in ("name", "category", "bankName", "bankCode", "accountNumber", "narration", "status"):
        if field in changes and changes[field] is None:
            raise HTTPException(status_code=422, detail=f"{field} cannot be null")

    new_bank_code = changes.get("bankCode", row.bank_code)
    new_account = changes.get("accountNumber", row.account_number)
    payment_details_changed = (new_bank_code, new_account) != (row.bank_code, row.account_number)
    if payment_details_changed:
        # Critical change: re-validate with the provider and drop the stale recipient code.
        if _duplicate_exists(db, user, new_bank_code, new_account, exclude=row.id):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This beneficiary is already saved")
        row.account_name = _resolve_or_http(directory, new_account, new_bank_code)
        row.bank_code = new_bank_code
        row.account_number = new_account
        row.paystack_recipient_code = None
    if "bankName" in changes:
        row.bank_name = changes["bankName"]
    for field, attr in (("name", "name"), ("category", "category"), ("narration", "narration"), ("status", "status")):
        if field in changes:
            setattr(row, attr, changes[field].strip() if isinstance(changes[field], str) else changes[field])
    record_audit(
        db, "BENEFICIARY_UPDATED", user.id, entity_type="BENEFICIARY", entity_id=row.id,
        metadata_json={"fields": sorted(changes.keys()), "revalidated": payment_details_changed},
        ip_address=_client_ip(request),
    )
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This beneficiary is already saved") from None
    db.refresh(row)
    return beneficiary_to_out(row)


@router.delete("/beneficiaries/{beneficiary_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_beneficiary(
    beneficiary_id: uuid.UUID,
    request: Request,
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> Response:
    row = _get_owned_beneficiary(db, user, beneficiary_id)
    name = row.name
    # Only the recipient row goes; transactions keep beneficiary_id (no FK) and destination_label.
    db.execute(delete(SplitRule).where(SplitRule.beneficiary_id == row.id))  # its rule goes with it
    db.delete(row)
    record_audit(
        db, "BENEFICIARY_DELETED", user.id, entity_type="BENEFICIARY", entity_id=beneficiary_id,
        metadata_json={"name": name}, ip_address=_client_ip(request),
    )
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
