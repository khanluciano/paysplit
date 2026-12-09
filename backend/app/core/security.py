from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timedelta, timezone

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import HTTPException, status

from app.core.config import get_settings

_password_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return _password_hasher.hash(password)


def verify_password(password: str, encoded: str) -> bool:
    try:
        return _password_hasher.verify(encoded, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def generate_otp() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def digest_otp(code: str, user_id: uuid.UUID) -> str:
    secret = get_settings().jwt_secret_key
    if len(secret.encode()) < 32:
        raise RuntimeError("JWT_SECRET_KEY must contain at least 32 bytes")
    return hmac.new(secret.encode(), f"{user_id}:{code}".encode(), hashlib.sha256).hexdigest()


def issue_access_token(user_id: uuid.UUID, email: str, is_email_verified: bool, token_version: int = 0) -> str:
    settings = get_settings()
    secret = settings.jwt_secret_key
    if len(secret.encode()) < 32:
        raise RuntimeError("JWT_SECRET_KEY must contain at least 32 bytes")
    now = datetime.now(timezone.utc)
    claims = {
        "sub": str(user_id),
        "email": email,
        "email_verified": is_email_verified,
        "iat": now,
        "exp": now + timedelta(minutes=settings.jwt_expiry_minutes),
        "iss": "paysplit-api",
        "aud": "paysplit-client",
        "jti": secrets.token_urlsafe(16),
        "tv": token_version,
    }
    return jwt.encode(claims, secret, algorithm="HS256")


def decode_access_token(token: str) -> dict:
    settings = get_settings()
    if len(settings.jwt_secret_key.encode()) < 32:
        raise RuntimeError("JWT_SECRET_KEY must contain at least 32 bytes")
    try:
        claims = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=["HS256"],
            audience="paysplit-client",
            issuer="paysplit-api",
            options={"require": ["sub", "email", "email_verified", "iat", "exp", "iss", "aud", "jti"]},
        )
        uuid.UUID(claims["sub"])
        if not isinstance(claims["email_verified"], bool):
            raise jwt.InvalidTokenError("invalid verified claim")
        return claims
    except (jwt.PyJWTError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired access token", headers={"WWW-Authenticate": "Bearer"}) from exc
