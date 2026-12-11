from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StringConstraints, field_validator

WalletColor = Literal["green", "red", "purple", "blue", "amber"]


class WalletCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=80)
    category: str = Field(default="General", min_length=1, max_length=40)
    targetKobo: StrictInt | None = Field(default=None, gt=0, le=10_000_000_000_000)
    description: str = Field(default="", max_length=300)
    color: WalletColor = "green"

    @field_validator("name", "category")
    @classmethod
    def not_blank(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value


class WalletUpdateRequest(BaseModel):
    """Partial update: only fields present in the request body are changed."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=80)
    category: str | None = Field(default=None, min_length=1, max_length=40)
    targetKobo: StrictInt | None = Field(default=None, gt=0, le=10_000_000_000_000)
    description: str | None = Field(default=None, max_length=300)
    color: WalletColor | None = None

    @field_validator("name", "category")
    @classmethod
    def not_blank(cls, value: str | None) -> str | None:
        if value is None:
            return value
        value = value.strip()
        if not value:
            raise ValueError("must not be blank")
        return value


class WalletOut(BaseModel):
    id: str
    name: str
    category: str
    description: str
    balanceKobo: int
    targetKobo: int | None
    totalAllocatedKobo: int
    totalMovedBackKobo: int
    color: WalletColor
    createdAt: str


class MoveToSalaryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amountKobo: StrictInt = Field(gt=0)


class MoveToSalaryResponse(BaseModel):
    transactionId: str
    reference: str
    amountKobo: int
    wallet: WalletOut
    salaryBalanceKobo: int


_AccountNumber = Annotated[str, StringConstraints(pattern=r"^\d{10}$")]
BeneficiaryStatus = Literal["ACTIVE", "PAUSED"]


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    if not value:
        raise ValueError("must not be blank")
    return value


class BeneficiaryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    category: str = Field(min_length=1, max_length=40)
    bankName: str = Field(min_length=1, max_length=120)
    bankCode: str = Field(min_length=1, max_length=16)
    accountNumber: _AccountNumber
    narration: str = Field(default="", max_length=120)

    @field_validator("name", "category", "bankName", "bankCode")
    @classmethod
    def not_blank(cls, value: str) -> str:
        return _clean(value)  # type: ignore[return-value]


class BeneficiaryUpdate(BaseModel):
    """Partial update. Changing the bank or account number triggers a fresh lookup."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    category: str | None = Field(default=None, min_length=1, max_length=40)
    bankName: str | None = Field(default=None, min_length=1, max_length=120)
    bankCode: str | None = Field(default=None, min_length=1, max_length=16)
    accountNumber: _AccountNumber | None = None
    narration: str | None = Field(default=None, max_length=120)
    status: BeneficiaryStatus | None = None

    @field_validator("name", "category", "bankName", "bankCode")
    @classmethod
    def not_blank(cls, value: str | None) -> str | None:
        return _clean(value)


class BeneficiaryOut(BaseModel):
    id: str
    name: str
    category: str
    bankName: str
    bankCode: str
    accountNumber: str  # masked, e.g. ******4857 — the full number is never returned
    accountName: str
    narration: str
    status: BeneficiaryStatus
    createdAt: str


class BankOut(BaseModel):
    name: str
    code: str


class ResolveAccountOut(BaseModel):
    accountName: str


# ----------------------------------------------------------------- Story 12: history, receipts, analytics
class TransactionOut(BaseModel):
    id: str
    reference: str
    providerReference: str | None = None
    destinationLabel: str
    category: str
    kind: str
    walletId: str | None = None
    beneficiaryId: str | None = None
    ruleId: str | None = None
    dateIso: str
    status: str
    amountKobo: int
    signedDisplayKobo: int
    feeKobo: int = 0
    note: str | None = None


class TransactionList(BaseModel):
    items: list[TransactionOut]
    total: int
    page: int
    pageSize: int


class TransactionDetailOut(TransactionOut):
    source: str
    destination: str
    ruleName: str | None = None
    executionId: str | None = None
    executionStatus: str | None = None
    failureReason: str | None = None
    receiptAvailable: bool


class CashFlowMonth(BaseModel):
    month: str  # "2026-12" (Africa/Lagos)
    label: str  # "Dec 26"
    salaryReceivedKobo: int
    toWalletsKobo: int
    toBeneficiariesKobo: int
    pendingToBeneficiariesKobo: int
    movedBackToSalaryKobo: int  # internal movement, never counted as income


class CashFlowTotals(BaseModel):
    salaryReceivedKobo: int
    distributedKobo: int
    pendingKobo: int
    paymentsReceived: int
    runsTotal: int
    runsSuccessful: int


class CashFlowOut(BaseModel):
    range: str
    months: list[CashFlowMonth]
    totals: CashFlowTotals


class NotificationItemOut(BaseModel):
    id: str
    title: str
    body: str
    createdAt: str
    read: bool
    linkTo: str | None = None


class NotificationList(BaseModel):
    items: list[NotificationItemOut]
    total: int
    unreadCount: int
    page: int
    pageSize: int
