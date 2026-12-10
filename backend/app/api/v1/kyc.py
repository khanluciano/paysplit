from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_db, get_verified_user
from app.core.audit import record_audit
from app.core.config import get_settings
from app.models.payment import KycVerification
from app.models.user import User
from app.schemas.kyc import KycStartResponse, KycStatusResponse
from app.services.kyc_provider import VerificationProviderError, get_verification_provider

router = APIRouter(prefix="/kyc", tags=["kyc"])

_NEXT_STEP_BY_STATUS = {
    "NOT_STARTED": "Start identity verification to unlock automated salary splitting.",
    "IN_PROGRESS": "Complete your verification session and liveness check.",
    "PENDING_REVIEW": "Your verification is under review. We will notify you once complete.",
    "ACTION_REQUIRED": "Your previous session expired or needs attention. Start a new session.",
    "APPROVED": "Verification approved. Automated salary splitting is unlocked.",
    "REJECTED": "Verification was declined. Please review the reason and retry.",
    "RE_VERIFICATION_REQUIRED": "Please complete re-verification to keep splitting unlocked.",
}


@router.post("/start", response_model=KycStartResponse)
async def start_kyc(
    request: Request,
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> KycStartResponse:
    if user.kyc_status == "APPROVED":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="KYC is already approved")

    if not (user.phone or "").strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Add your phone number before starting identity verification",
        )

    settings = get_settings()
    callback_url = f"{settings.frontend_url.rstrip('/')}/kyc"
    try:
        provider = get_verification_provider()
        session = await provider.start_session(user_id=user.id, callback_url=callback_url)
    except VerificationProviderError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc

    db.add(
        KycVerification(
            user_id=user.id,
            provider=session.provider,
            session_id=session.session_id,
            session_url=session.verification_url,
            normalized_status=session.status,
            raw_status=session.raw_status,
        )
    )
    user.kyc_status = session.status
    record_audit(
        db,
        "KYC_STARTED",
        user.id,
        entity_type="KYC",
        entity_id=session.session_id,
        metadata_json={"provider": session.provider},
        ip_address=request.client.host if request.client else None,
    )
    db.commit()

    return KycStartResponse(
        sessionId=session.session_id,
        verificationUrl=session.verification_url,
        status=session.status,
    )


@router.get("/status", response_model=KycStatusResponse)
def get_kyc_status(
    user: User = Depends(get_verified_user),
    db: Session = Depends(get_db),
) -> KycStatusResponse:
    latest = db.scalar(
        select(KycVerification)
        .where(KycVerification.user_id == user.id)
        .order_by(KycVerification.created_at.desc())
    )
    current_status = user.kyc_status
    return KycStatusResponse(
        status=current_status,
        tierLabel=user.tier_label,
        idType=user.kyc_id_type,
        last4=user.kyc_last4,
        reason=latest.reason if latest else None,
        nextStep=_NEXT_STEP_BY_STATUS.get(current_status, "Check your verification status."),
    )
