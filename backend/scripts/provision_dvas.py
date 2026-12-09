"""Backfill: create a Paystack dedicated account for every KYC-approved user who has none.

Usage (from backend/):  .venv/bin/python -m scripts.provision_dvas [--dry-run]
Users with no phone number (or no last name) are skipped and listed so you can fix their profile.
"""
from __future__ import annotations

import sys

from sqlalchemy import select

from app.core.database import SessionLocal
from app.models.user import User
from app.providers.paystack import get_dva_provider
from app.services import dva_service


def main() -> int:
    dry_run = "--dry-run" in sys.argv
    provider = get_dva_provider()
    counts: dict[str, int] = {}
    with SessionLocal() as db:
        ids = db.scalars(
            select(User.id).where(User.kyc_status == "APPROVED", User.dva_account_number.is_(None), User.role == "USER")
        ).all()
        print(f"{len(ids)} approved user(s) without a dedicated account")
        for uid in ids:
            user = db.get(User, uid)
            if dry_run:
                print(f"  would provision: {user.email}")
                continue
            result = dva_service.provision_dva_for_user(db, user, provider)
            counts[result.status] = counts.get(result.status, 0) + 1
            extra = f" (needs: {', '.join(result.missing)})" if result.missing else (f" ({result.detail})" if result.detail else "")
            print(f"  {user.email}: {result.status}{extra}")
    print("summary:", counts or "dry run")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
