from __future__ import annotations

import httpx

from app.core.config import get_settings


class EmailDeliveryError(Exception):
    """Raised when the configured email provider rejects delivery."""


class BrevoEmailProvider:
    def __init__(self, client: httpx.AsyncClient | None = None):
        self._client = client

    async def _send(self, email: str, subject: str, text_content: str) -> None:
        settings = get_settings()
        if not settings.brevo_api_key or not settings.email_from:
            raise EmailDeliveryError("Email provider is not configured")
        payload = {
            "sender": {"email": settings.email_from},
            "to": [{"email": email}],
            "subject": subject,
            "textContent": text_content,
        }
        headers = {
            "api-key": settings.brevo_api_key,
            "accept": "application/json",
            "content-type": "application/json",
        }
        try:
            if self._client:
                response = await self._client.post(
                    f"{settings.brevo_base_url.rstrip('/')}/smtp/email",
                    json=payload,
                    headers=headers,
                )
            else:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    response = await client.post(
                        f"{settings.brevo_base_url.rstrip('/')}/smtp/email",
                        json=payload,
                        headers=headers,
                    )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise EmailDeliveryError("Email delivery failed") from exc

    async def send_verification_code(self, email: str, code: str) -> None:
        await self._send(
            email=email,
            subject="Your PaySplit verification code",
            text_content=f"Your PaySplit verification code is {code}. It expires in 10 minutes.",
        )

    async def send_kyc_status_email(self, email: str, status: str, reason: str | None = None) -> None:
        if status == "APPROVED":
            subject = "PaySplit KYC Verification Approved"
            body = "Your identity verification has been approved. Automated salary splitting is now unlocked."
        else:
            subject = "PaySplit KYC Verification Update"
            detail = f" Reason: {reason}" if reason else ""
            body = f"Your identity verification status is now {status}.{detail}"
        await self._send(email=email, subject=subject, text_content=body)


    async def send_salary_received_email(self, email: str, amount_kobo: int, sandbox: bool = False) -> None:
        naira = f"{amount_kobo // 100:,}.{amount_kobo % 100:02d}"
        tag = " (sandbox test)" if sandbox else ""
        await self._send(
            email=email,
            subject=f"PaySplit: salary received{tag}",
            text_content=f"We received NGN {naira} in your PaySplit salary account{tag}.",
        )


    async def send_split_summary_email(self, email: str, status: str, allocated_kobo: int, remaining_kobo: int) -> None:
        def naira(k: int) -> str:
            return f"{k // 100:,}.{k % 100:02d}"

        await self._send(
            email=email,
            subject=f"PaySplit: your salary split ({status})",
            text_content=f"Your salary split is {status.lower()}. NGN {naira(allocated_kobo)} was allocated and NGN {naira(remaining_kobo)} remains in your salary account.",
        )


    async def send_transfer_result_email(self, email: str, ok: bool, amount_kobo: int, recipient: str, reason: str | None = None) -> None:
        naira = f"{amount_kobo // 100:,}.{amount_kobo % 100:02d}"
        if ok:
            await self._send(email=email, subject="PaySplit: transfer sent",
                             text_content=f"NGN {naira} was sent to {recipient}. You can download the receipt from your transactions.")
        else:
            why = f" Reason: {reason}." if reason else ""
            await self._send(email=email, subject="PaySplit: transfer failed",
                             text_content=f"The transfer of NGN {naira} to {recipient} did not go through.{why} The money is back in your salary account.")


    async def send_password_reset_code(self, email: str, code: str, minutes: int = 10) -> None:
        await self._send(
            email=email,
            subject="Your PaySplit password reset code",
            text_content=(
                f"Your PaySplit password reset code is {code}. It expires in {minutes} minutes. "
                "If you did not ask for this, ignore this email: your password has not changed."
            ),
        )

    async def send_mfa_code(self, email: str, code: str, minutes: int = 10) -> None:
        await self._send(
            email=email,
            subject="Your PaySplit sign-in code",
            text_content=f"Your PaySplit security code is {code}. It expires in {minutes} minutes. PaySplit staff never ask for this code.",
        )

    async def send_security_alert(self, email: str, title: str, detail: str) -> None:
        await self._send(
            email=email,
            subject=f"PaySplit security alert: {title}",
            text_content=f"{detail}\n\nIf this was not you, reset your password immediately.",
        )


email_provider = BrevoEmailProvider()
