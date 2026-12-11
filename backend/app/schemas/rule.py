from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator

RuleType = Literal["FIXED_KOBO", "PERCENT_OF_SALARY"]
DestinationType = Literal["WALLET", "BENEFICIARY"]
RuleStatus = Literal["ACTIVE", "PAUSED", "DRAFT"]


def check_value(rule_type: str, value: int) -> None:
    """Fixed amounts are positive whole kobo; percentages are whole numbers 1-100."""
    if rule_type == "FIXED_KOBO" and value <= 0:
        raise ValueError("A fixed amount must be greater than zero")
    if rule_type == "PERCENT_OF_SALARY" and not 1 <= value <= 100:
        raise ValueError("A percentage must be a whole number from 1 to 100")


def _strip(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    if not value:
        raise ValueError("must not be blank")
    return value


class RuleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    priority: StrictInt = Field(ge=1, le=10)
    ruleType: RuleType
    value: StrictInt = Field(le=10_000_000_000_000)
    destinationType: DestinationType
    targetWalletId: uuid.UUID | None = None
    beneficiaryId: uuid.UUID | None = None
    status: RuleStatus = "DRAFT"

    _name = field_validator("name")(lambda cls, v: _strip(v))  # type: ignore[misc]

    @model_validator(mode="after")
    def validate_rule(self) -> "RuleCreate":
        check_value(self.ruleType, self.value)
        if self.destinationType == "WALLET" and (self.targetWalletId is None or self.beneficiaryId is not None):
            raise ValueError("A wallet rule needs targetWalletId and no beneficiaryId")
        if self.destinationType == "BENEFICIARY" and (self.beneficiaryId is None or self.targetWalletId is not None):
            raise ValueError("A beneficiary rule needs beneficiaryId and no targetWalletId")
        return self


class RuleUpdate(BaseModel):
    """Partial update. The destination cannot be changed — create a new rule for another destination."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    priority: StrictInt | None = Field(default=None, ge=1, le=10)
    ruleType: RuleType | None = None
    value: StrictInt | None = Field(default=None, le=10_000_000_000_000)
    status: RuleStatus | None = None

    _name = field_validator("name")(lambda cls, v: _strip(v))  # type: ignore[misc]


class ReorderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ruleIds: list[uuid.UUID] = Field(min_length=1, max_length=200)


class RuleOut(BaseModel):
    id: str
    name: str
    priority: int
    ruleType: RuleType
    value: int
    destinationType: DestinationType
    targetWalletId: str | None
    beneficiaryId: str | None
    status: RuleStatus
    allocatedThisMonthKobo: int  # filled in by Story 10 (split executions)
    createdAt: str
    updatedAt: str


# ----------------------------------------------------------------- Story 10: splits
class PlanLineOut(BaseModel):
    ruleId: str
    ruleName: str
    destinationType: DestinationType
    destinationLabel: str
    priority: int
    requestedKobo: int
    actualKobo: int
    status: str  # Planned | Skipped (preview) ; Success | Pending | Skipped | Failed (history)
    reason: str | None = None
    availableKobo: int | None = None
    transactionId: str | None = None


class PreviewOut(BaseModel):
    baseKobo: int
    availableKobo: int
    lines: list[PlanLineOut]
    totalAllocatedKobo: int
    remainingKobo: int
    unsplitPaymentCount: int
    canRun: bool
    notes: list[str]


class RunResponse(BaseModel):
    result: str  # executed | duplicate
    executionId: str | None
    status: str | None


class ExecutionOut(BaseModel):
    id: str
    triggerType: str
    payCycle: str
    salaryAmountKobo: int
    totalWalletsKobo: int
    totalBeneficiariesKobo: int
    remainingKobo: int
    status: str
    createdAt: str


class ExecutionDetailOut(ExecutionOut):
    items: list[PlanLineOut]
    sourcePaymentIds: list[str]


class ExecutionList(BaseModel):
    items: list[ExecutionOut]
    total: int
    page: int
    pageSize: int
