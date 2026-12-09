"""Public (unauthenticated) routes that back the marketing landing page."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, EmailStr, field_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.core.config import get_settings
from app.core.rate_limit import limiter
from app.models.waitlist import WaitlistEntry

router = APIRouter(prefix="/public", tags=["public"])

_FEATURES = [
    {
        "title": "Rules that run themselves",
        "body": "Set fixed or percentage rules once. Every confirmed salary is split in priority order.",
    },
    {
        "title": "Wallets with real targets",
        "body": "Create purpose-based wallets, track progress, and move money back to your salary account when you need it.",
    },
    {
        "title": "Every kobo accounted for",
        "body": "A double-entry ledger means balances are derived from records that are never edited in place.",
    },
    {
        "title": "Verified before money moves",
        "body": "Identity and liveness checks gate transfers, enforced on the server, not just in the app.",
    },
]


class StoreLink(BaseModel):
    url: str | None
    available: bool


class LandingContent(BaseModel):
    headline: str
    subheadline: str
    features: list[dict[str, str]]
    appStore: StoreLink
    googlePlay: StoreLink


class WaitlistRequest(BaseModel):
    email: EmailStr
    platform: Literal["ios", "android", "web"] = "web"

    @field_validator("email")
    @classmethod
    def normalize(cls, value: str) -> str:
        return value.strip().lower()


class WaitlistResponse(BaseModel):
    message: str


@router.get("/landing", response_model=LandingContent)
def landing_content() -> LandingContent:
    settings = get_settings()
    return LandingContent(
        headline="We automate salary partitions that ignite financial clarity.",
        subheadline="Route every salary into wallets and beneficiaries, automatically, with a record of every movement.",
        features=_FEATURES,
        appStore=StoreLink(url=settings.app_store_url or None, available=bool(settings.app_store_url)),
        googlePlay=StoreLink(url=settings.google_play_url or None, available=bool(settings.google_play_url)),
    )


@router.post("/waitlist", response_model=WaitlistResponse)
@limiter.limit("5/minute")
def join_waitlist(payload: WaitlistRequest, request: Request, db: Session = Depends(get_db)) -> WaitlistResponse:
    """Idempotent and enumeration-safe: the same reply whether or not the email was already listed."""
    message = "Thanks! We'll email you when the app is ready."
    exists = db.scalar(
        select(WaitlistEntry.id).where(WaitlistEntry.email == payload.email, WaitlistEntry.platform == payload.platform)
    )
    if exists is None:
        db.add(WaitlistEntry(email=payload.email, platform=payload.platform))
        try:
            db.commit()
        except IntegrityError:
            db.rollback()  # a concurrent identical request won the race
    return WaitlistResponse(message=message)
