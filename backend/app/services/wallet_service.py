from __future__ import annotations

import secrets
import string
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.payment import Wallet
from app.schemas.ledger import WalletOut
from app.services.ledger_service import get_account_totals_kobo


def new_wallet_account_number() -> str:
    return "PS" + "".join(secrets.choice(string.digits) for _ in range(18))


def wallet_to_out(wallet: Wallet, credits_kobo: int, debits_kobo: int) -> WalletOut:
    """Balances are derived from ledger lines: credits in, debits out."""
    return WalletOut(
        id=str(wallet.id),
        name=wallet.name,
        category=wallet.category,
        description=wallet.description,
        balanceKobo=credits_kobo - debits_kobo,
        targetKobo=wallet.target_kobo,
        totalAllocatedKobo=credits_kobo,
        totalMovedBackKobo=debits_kobo,
        color=wallet.color,  # type: ignore[arg-type]
        createdAt=wallet.created_at.isoformat(),
    )


def list_wallets_out(db: Session, user_id: uuid.UUID) -> list[WalletOut]:
    wallets = db.scalars(
        select(Wallet).where(Wallet.user_id == user_id).order_by(Wallet.created_at.asc(), Wallet.id.asc())
    ).all()
    totals = get_account_totals_kobo(db, [w.account_id for w in wallets])
    return [wallet_to_out(w, *totals[w.account_id]) for w in wallets]


def single_wallet_out(db: Session, wallet: Wallet) -> WalletOut:
    credits, debits = get_account_totals_kobo(db, [wallet.account_id])[wallet.account_id]
    return wallet_to_out(wallet, credits, debits)
