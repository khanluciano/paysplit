"""Create or promote an admin account.

Usage (from backend/):
    ADMIN_EMAIL=you@example.com .venv/bin/python -m scripts.create_admin
The password is read from ADMIN_PASSWORD or prompted for; it is never stored in the repo.
"""
from __future__ import annotations

import getpass
import os
import sys

from sqlalchemy import select

from app.core.audit import record_audit
from app.core.database import SessionLocal
from app.core.security import hash_password
from app.models.user import User


def main() -> int:
    email = (os.environ.get("ADMIN_EMAIL") or input("Admin email: ")).strip().lower()
    name = os.environ.get("ADMIN_NAME") or "PaySplit Admin"
    password = os.environ.get("ADMIN_PASSWORD") or getpass.getpass("Admin password (min 12 chars): ")
    if "@" not in email or len(password) < 12:
        print("A valid email and a password of at least 12 characters are required.", file=sys.stderr)
        return 1
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email))
        if user is None:
            user = User(full_name=name, email=email, password_hash=hash_password(password))
            db.add(user)
            action = "created"
        else:
            user.password_hash = hash_password(password)
            user.token_version += 1  # the password just changed: every session signed in before this must end
            action = "promoted"
        user.role = "ADMIN"
        user.is_email_verified = True
        db.flush()
        record_audit(db, "ADMIN_CREATED" if action == "created" else "ADMIN_PROMOTED", user.id,
                     entity_type="USER", entity_id=user.id, metadata_json={"via": "scripts.create_admin"})
        db.commit()
    print(f"Admin {action}: {email}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
