# backend/app/services/kyc_provider.py
from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Protocol

import httpx

from app.core.config import get_settings

_DIDIT_STATUS_MAP = {
    "not started": "NOT_STARTED",
    "in progress": "IN_PROGRESS",
    "in review": "PENDING_REVIEW",
    "pending": "PENDING_REVIEW",
    "approved": "APPROVED",
    "declined": "REJECTED",
    "rejected": "REJECTED",
    "expired": "ACTION_REQUIRED",
    "abandoned": "ACTION_REQUIRED",
    "kyc expired": "RE_VERIFICATION_REQUIRED",
}


def map_didit_status(raw_status: str | None) -> str:
    """Map Didit session status strings into normalized internal KYC statuses."""
    if not raw_status:
        return "IN_PROGRESS"
    return _DIDIT_STATUS_MAP.get(raw_status.strip().lower(), "IN_PROGRESS")


def _didit_error_detail(response: httpx.Response) -> str | None:
    try:
        body = response.json()
    except ValueError:
        return None
    if not isinstance(body, dict):
        return None

    for field in ("detail", "message", "error"):
        detail = body.get(field)
        if isinstance(detail, str):
            return detail
        if isinstance(detail, list):
            messages = [
                item["msg"]
                for item in detail
                if isinstance(item, dict) and isinstance(item.get("msg"), str)
            ]
            if messages:
                return "; ".join(messages)

    field_errors = []
    for field in (
        "workflow_id",
        "callback",
        "vendor_data",
        "language",
        "sandbox_scenario",
        "portrait_image",
        "address",
        "contact_details",
    ):
        detail = body.get(field)
        if isinstance(detail, str):
            field_errors.append(f"{field}: {detail}")
        elif isinstance(detail, list) and all(isinstance(item, str) for item in detail):
            field_errors.append(f"{field}: {'; '.join(detail)}")
    if field_errors:
        return "; ".join(field_errors)
    return None


@dataclass(frozen=True)
class KycSessionResult:
    session_id: str
    verification_url: str
    status: str
    provider: str
    raw_status: str


class VerificationProviderError(Exception):
    """Raised when an upstream or provider verification call fails."""


class VerificationProvider(Protocol):
    async def start_session(
        self,
        user_id: uuid.UUID,
        callback_url: str,
    ) -> KycSessionResult:
        ...


class DiditVerificationProvider:
    """Didit v3 hosted KYC + liveness session client."""

    def __init__(
        self,
        api_key: str,
        workflow_id: str,
        base_url: str = "https://verification.didit.me",
        timeout: float = 10.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.api_key = api_key
        self.workflow_id = workflow_id
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._client = client

    async def start_session(self, user_id: uuid.UUID, callback_url: str) -> KycSessionResult:
        if not self.api_key.strip() or not self.workflow_id.strip():
            raise VerificationProviderError(
                "DIDIT_API_KEY and DIDIT_WORKFLOW_ID are required to start KYC verification"
            )

        payload = {
            "workflow_id": self.workflow_id,
            "vendor_data": str(user_id),
            "callback": callback_url,
        }
        headers = {
            "x-api-key": self.api_key,
            "Content-Type": "application/json",
        }
        try:
            if self._client is not None:
                response = await self._client.post(
                    f"{self.base_url}/v3/session/",
                    json=payload,
                    headers=headers,
                )
            else:
                async with httpx.AsyncClient(timeout=self.timeout) as client:
                    response = await client.post(
                        f"{self.base_url}/v3/session/",
                        json=payload,
                        headers=headers,
                    )
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            detail = _didit_error_detail(exc.response)
            if detail:
                for sensitive_value in (self.api_key, self.workflow_id, str(user_id), callback_url):
                    if sensitive_value:
                        detail = detail.replace(sensitive_value, "[redacted]")
                detail = detail[:300]
                message = f"Didit session creation failed with HTTP {exc.response.status_code}: {detail}"
            else:
                message = f"Didit session creation failed with HTTP {exc.response.status_code}"
            raise VerificationProviderError(message) from exc
        except httpx.HTTPError as exc:
            raise VerificationProviderError(f"Didit session creation failed: {exc}") from exc

        try:
            data = response.json()
        except ValueError as exc:
            raise VerificationProviderError("Didit returned an invalid session response") from exc
        if not isinstance(data, dict):
            raise VerificationProviderError("Didit returned an invalid session response")

        session_id = data.get("session_id")
        verification_url = data.get("url")
        raw_status = data.get("status") or "Not Started"
        if not isinstance(session_id, str) or not session_id.strip():
            raise VerificationProviderError("Didit session response is missing session_id")
        if not isinstance(verification_url, str) or not verification_url.strip():
            raise VerificationProviderError("Didit session response is missing url")
        if not isinstance(raw_status, str):
            raise VerificationProviderError("Didit session response has an invalid status")

        return KycSessionResult(
            session_id=session_id,
            verification_url=verification_url,
            status=map_didit_status(raw_status),
            provider="didit",
            raw_status=raw_status,
        )


def get_verification_provider() -> VerificationProvider:
    """Return the configured hosted-session KYC provider."""
    settings = get_settings()
    if settings.kyc_provider.strip().lower() != "didit":
        raise VerificationProviderError(
            f"Unsupported KYC provider '{settings.kyc_provider}'; Didit is required"
        )
    return DiditVerificationProvider(
        api_key=settings.didit_api_key,
        workflow_id=settings.didit_workflow_id,
        base_url=settings.didit_base_url,
    )


