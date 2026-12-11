"""Paystack adapter for bank directory + account-name lookup.

The rest of the app depends on the ``BankDirectory`` protocol, never on Paystack directly,
so another rail can be swapped in (Appendix B of the assessment scope).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import httpx

from app.core.config import get_settings

PAYSTACK_BASE_URL = "https://api.paystack.co"


class ProviderError(Exception):
    """The provider could not be reached or returned an unusable response (maps to 503)."""


class AccountLookupError(Exception):
    """The provider answered but the account could not be verified (maps to 422)."""


class DedicatedAccountError(Exception):
    """Paystack understood the request but refused it (bad data, customer not eligible...)."""


@dataclass(frozen=True)
class Bank:
    name: str
    code: str


class TransferRejected(Exception):
    """Paystack refused the transfer outright (bad recipient, amount too small, balance...). It will not succeed on retry."""


class TransferNotFound(Exception):
    """Paystack has no transfer with this reference: it was never created."""


@dataclass(frozen=True)
class TransferResult:
    reference: str
    status: str  # Paystack's own word: success | failed | reversed | pending | otp | processing | queued ...
    transfer_code: str | None
    amount_kobo: int | None = None
    reason: str | None = None  # failure detail when there is one


class TransactionNotFound(Exception):
    """Paystack has no such transaction reference."""


@dataclass(frozen=True)
class VerifiedTransaction:
    reference: str
    status: str
    amount_kobo: int
    currency: str


@dataclass(frozen=True)
class DedicatedAccount:
    account_number: str
    account_name: str
    bank_name: str


TEST_BANK = Bank(name="Paystack Test Bank (test mode)", code="001")


class BankDirectory(Protocol):
    def list_banks(self) -> list[Bank]: ...

    def resolve_account(self, account_number: str, bank_code: str) -> str: ...


class PaystackProvider:
    def __init__(self, secret_key: str | None = None, base_url: str = PAYSTACK_BASE_URL, timeout: float = 10.0) -> None:
        self._secret = secret_key if secret_key is not None else get_settings().paystack_secret_key
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout

    def _get(self, path: str, params: dict[str, str]) -> httpx.Response:
        if not self._secret.strip():
            raise ProviderError("Bank lookup is not configured")
        try:
            return httpx.get(
                f"{self._base_url}{path}",
                params=params,
                headers={"Authorization": f"Bearer {self._secret}"},
                timeout=self._timeout,
            )
        except httpx.HTTPError as exc:
            # Never include the request (it carries the secret) in the message.
            raise ProviderError("Bank lookup is temporarily unavailable") from exc

    def list_banks(self) -> list[Bank]:
        res = self._get("/bank", {"country": "nigeria", "perPage": "200"})
        if res.status_code >= 500:
            raise ProviderError("Bank lookup is temporarily unavailable")
        if res.status_code != 200:
            raise ProviderError("Bank list could not be loaded")
        try:
            rows = res.json().get("data", [])
            banks = {(b["code"], b["name"]) for b in rows if b.get("code") and b.get("name") and b.get("active", True)}
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise ProviderError("Bank list could not be loaded") from exc
        result = [Bank(name=n, code=c) for c, n in sorted(banks, key=lambda x: x[1])]
        if self._secret.startswith("sk_test_") and all(b.code != TEST_BANK.code for b in result):
            # Test mode only allows 3 real bank resolves a day; Paystack's test bank has no such limit.
            result.insert(0, TEST_BANK)
        return result

    def resolve_account(self, account_number: str, bank_code: str) -> str:
        res = self._get("/bank/resolve", {"account_number": account_number, "bank_code": bank_code})
        if res.status_code >= 500 or res.status_code == 429:
            raise ProviderError("Account lookup is temporarily unavailable")
        if res.status_code in (400, 404, 422):
            raise AccountLookupError("We couldn't verify that account. Check the bank and account number.")
        if res.status_code != 200:
            raise ProviderError("Account lookup failed")
        try:
            name = str(res.json()["data"]["account_name"]).strip()
        except (ValueError, KeyError, TypeError) as exc:
            raise ProviderError("Account lookup returned an unexpected response") from exc
        if not name:
            raise AccountLookupError("We couldn't verify that account. Check the bank and account number.")
        return name

    # ------------------------------------------------------------ dedicated virtual accounts
    def _request(self, method: str, path: str, **kwargs) -> httpx.Response:
        if not self._secret.strip():
            raise ProviderError("Paystack is not configured")
        try:
            return httpx.request(
                method,
                f"{self._base_url}{path}",
                headers={"Authorization": f"Bearer {self._secret}"},
                timeout=self._timeout,
                **kwargs,
            )
        except httpx.HTTPError as exc:
            raise ProviderError("Paystack is temporarily unavailable") from exc  # never echo the request

    @staticmethod
    def _message(res: httpx.Response) -> str:
        try:
            return str(res.json().get("message", ""))[:200]
        except (ValueError, AttributeError):
            return ""

    def _data(self, res: httpx.Response) -> dict:
        if res.status_code in (401, 403):
            raise ProviderError("Paystack rejected our credentials or this feature is not enabled")
        if res.status_code == 429 or res.status_code >= 500:
            raise ProviderError("Paystack is temporarily unavailable")
        if res.status_code in (400, 404, 409, 422):
            raise DedicatedAccountError(self._message(res) or "Paystack could not process the request")
        if res.status_code not in (200, 201):
            raise ProviderError("Paystack returned an unexpected response")
        try:
            data = res.json()["data"]
        except (ValueError, KeyError, TypeError) as exc:
            raise ProviderError("Paystack returned an unexpected response") from exc
        if not isinstance(data, dict):
            raise ProviderError("Paystack returned an unexpected response")
        return data

    def verify_transaction(self, reference: str) -> VerifiedTransaction:
        """Ask Paystack directly (not the webhook) whether this payment really succeeded, and for how much."""
        from urllib.parse import quote

        res = self._request("GET", f"/transaction/verify/{quote(reference, safe='')}")
        if res.status_code in (400, 404):
            raise TransactionNotFound(reference)
        data = self._data(res)
        amount = data.get("amount")
        if not isinstance(amount, int) or isinstance(amount, bool):
            raise ProviderError("Paystack returned an unexpected response")
        return VerifiedTransaction(
            reference=str(data.get("reference", reference)),
            status=str(data.get("status", "")),
            amount_kobo=amount,
            currency=str(data.get("currency", "")),
        )

    def create_customer(self, email: str, first_name: str, last_name: str, phone: str) -> str:
        """Create (or fetch, if it already exists) the Paystack customer and return its customer_code."""
        res = self._request(
            "POST", "/customer", json={"email": email, "first_name": first_name, "last_name": last_name, "phone": phone}
        )
        try:
            return str(self._data(res)["customer_code"])
        except DedicatedAccountError:
            # Most likely "customer already exists": look it up by email instead of failing.
            existing = self._request("GET", f"/customer/{email}")
            return str(self._data(existing)["customer_code"])
        except KeyError as exc:
            raise ProviderError("Paystack returned an unexpected response") from exc

    def create_dedicated_account(self, customer_code: str, preferred_bank: str) -> DedicatedAccount:
        res = self._request("POST", "/dedicated_account", json={"customer": customer_code, "preferred_bank": preferred_bank})
        data = self._data(res)
        try:
            number = str(data["account_number"]).strip()
            name = str(data["account_name"]).strip()
            bank = str((data.get("bank") or {}).get("name") or preferred_bank).strip()
        except KeyError as exc:
            raise ProviderError("Paystack returned an unexpected response") from exc
        if not number or not name:
            raise ProviderError("Paystack returned an unexpected response")
        return DedicatedAccount(account_number=number, account_name=name, bank_name=bank)

    # ------------------------------------------------------------ transfers (Story 14)
    def create_transfer_recipient(self, name: str, account_number: str, bank_code: str) -> str:
        """Register a bank account as a payee; returns the recipient_code. Idempotent on Paystack's side per account."""
        res = self._request("POST", "/transferrecipient", json={
            "type": "nuban", "name": name[:100], "account_number": account_number, "bank_code": bank_code, "currency": "NGN"})
        try:
            return str(self._transfer_data(res)["recipient_code"])
        except KeyError as exc:
            raise ProviderError("Paystack returned an unexpected response") from exc

    def initiate_transfer(self, *, recipient_code: str, amount_kobo: int, reference: str, reason: str) -> TransferResult:
        res = self._request("POST", "/transfer", json={
            "source": "balance", "amount": amount_kobo, "recipient": recipient_code, "reference": reference, "reason": reason[:100]})
        return self._to_transfer(self._transfer_data(res), reference)

    def finalize_transfer(self, transfer_code: str, otp: str) -> TransferResult:
        res = self._request("POST", "/transfer/finalize_transfer", json={"transfer_code": transfer_code, "otp": otp})
        return self._to_transfer(self._transfer_data(res), "")

    def verify_transfer(self, reference: str) -> TransferResult:
        """Paystack's own record of a transfer. Used before ever retrying, so an uncertain result never pays twice."""
        from urllib.parse import quote

        res = self._request("GET", f"/transfer/verify/{quote(reference, safe='')}")
        if res.status_code in (400, 404):
            raise TransferNotFound(reference)
        return self._to_transfer(self._data(res), reference)

    def _transfer_data(self, res: httpx.Response) -> dict:
        """Like _data, but a 4xx on a transfer means 'definitely refused', not 'try again'."""
        if res.status_code in (400, 404, 409, 422):
            raise TransferRejected(self._message(res) or "Paystack rejected the transfer")
        return self._data(res)

    @staticmethod
    def _to_transfer(data: dict, fallback_reference: str) -> TransferResult:
        amount = data.get("amount")
        return TransferResult(
            reference=str(data.get("reference") or fallback_reference),
            status=str(data.get("status", "")).lower(),
            transfer_code=str(data["transfer_code"]) if data.get("transfer_code") else None,
            amount_kobo=amount if isinstance(amount, int) and not isinstance(amount, bool) else None,
            reason=str(data.get("failures") or data.get("message") or "")[:200] or None,
        )


class TransactionVerifier(Protocol):
    def verify_transaction(self, reference: str) -> VerifiedTransaction: ...


class DedicatedAccountProvider(Protocol):
    def create_customer(self, email: str, first_name: str, last_name: str, phone: str) -> str: ...

    def create_dedicated_account(self, customer_code: str, preferred_bank: str) -> DedicatedAccount: ...


class TransferProvider(Protocol):
    def create_transfer_recipient(self, name: str, account_number: str, bank_code: str) -> str: ...

    def initiate_transfer(self, *, recipient_code: str, amount_kobo: int, reference: str, reason: str) -> TransferResult: ...

    def finalize_transfer(self, transfer_code: str, otp: str) -> TransferResult: ...

    def verify_transfer(self, reference: str) -> TransferResult: ...


class PaymentProvider(BankDirectory, TransactionVerifier, DedicatedAccountProvider, TransferProvider, Protocol):
    """Everything PaySplit needs from a payment rail, in one contract.

    The split engine, ledger and scheduler only know this interface, never Paystack. To use another rail
    (Flutterwave, Stripe, ...) write a class with these methods and return it from ``get_payment_provider``:

    * bank list + account-name lookup      (``list_banks``, ``resolve_account``)
    * confirm an incoming payment          (``verify_transaction``)
    * give a user a collection account     (``create_customer``, ``create_dedicated_account``)
    * pay a beneficiary, safely retryable  (``create_transfer_recipient``, ``initiate_transfer``,
                                            ``finalize_transfer``, ``verify_transfer``)

    Incoming provider webhooks are verified in ``services/webhook_security.py`` and handled in ``api/v1/webhooks.py``.
    """


def get_payment_provider() -> PaymentProvider:
    """The one place that decides which payment rail is in use."""
    return PaystackProvider()


# Narrow views of the same provider, kept so a caller (or a test) can ask for just the part it needs.
def get_transfer_provider() -> TransferProvider:
    return get_payment_provider()


def get_bank_directory() -> BankDirectory:
    return get_payment_provider()


def get_dva_provider() -> DedicatedAccountProvider:
    return get_payment_provider()


def get_transaction_verifier() -> TransactionVerifier:
    return get_payment_provider()
