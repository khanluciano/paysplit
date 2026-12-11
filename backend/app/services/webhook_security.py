from __future__ import annotations

import hashlib
import hmac
import json
import time


def verify_paystack_signature(raw_body: bytes, signature_header: str | None, secret_key: str) -> bool:
    """Verify Paystack's HMAC-SHA512 webhook signature."""
    if not signature_header or not secret_key:
        return False

    expected = hmac.new(
        key=secret_key.encode("utf-8"),
        msg=raw_body,
        digestmod=hashlib.sha512,
    ).hexdigest()

    return hmac.compare_digest(expected, signature_header.strip())


def _shorten_floats(value):
    """Didit canonicalises whole-number floats (1.0) to integers (1) before signing; do the same."""
    if isinstance(value, dict):
        return {k: _shorten_floats(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_shorten_floats(v) for v in value]
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def verify_didit_signature(
    payload: dict,
    signature_header: str | None,
    timestamp_header: str | None,
    webhook_secret: str,
    max_age_seconds: int = 300,
    now_ts: int | None = None,
) -> bool:
    """Verify Didit X-Signature-V2 (HMAC-SHA256 over canonical JSON) and X-Timestamp freshness."""
    if not signature_header or not timestamp_header or not webhook_secret:
        return False
    try:
        ts = int(timestamp_header.strip())
    except ValueError:
        return False

    current = int(time.time()) if now_ts is None else now_ts
    if abs(current - ts) > max_age_seconds:
        return False

    canonical = json.dumps(_shorten_floats(payload), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    expected = hmac.new(
        key=webhook_secret.encode("utf-8"),
        msg=canonical,
        digestmod=hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature_header.strip())