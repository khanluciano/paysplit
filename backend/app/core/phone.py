"""Country-aware phone validation (FR-03). Returns a normalised number or raises ValueError."""
from __future__ import annotations

import re


def normalize_phone(country: str, phone: str) -> str:
    raw = re.sub(r"[\s\-().]", "", phone.strip())
    if not raw:
        raise ValueError("Phone number is required")
    if not re.fullmatch(r"\+?\d+", raw):
        raise ValueError("Phone number may only contain digits and an optional leading +")
    if country.upper() == "NG":
        digits = raw.lstrip("+")
        if digits.startswith("234"):
            local = digits[3:]
        elif digits.startswith("0"):
            local = digits[1:]
        else:
            local = digits
        if not re.fullmatch(r"[789]\d{9}", local):
            raise ValueError("Enter a valid Nigerian mobile number, e.g. 0803 123 4567 or +234 803 123 4567")
        return f"+234{local}"
    digits = raw.lstrip("+")
    if not raw.startswith("+") or not 8 <= len(digits) <= 15:
        raise ValueError("Enter the number in international format, e.g. +14155550123")
    return f"+{digits}"
