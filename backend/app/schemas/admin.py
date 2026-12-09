from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, StrictInt

from app.schemas.auth import UserResponse
from app.schemas.ledger import WalletOut
from app.schemas.rule import PlanLineOut


class AdminAuthResponse(BaseModel):
    accessToken: str
    user: UserResponse


class AdminProfileOut(BaseModel):
    id: str
    firstName: str
    lastName: str
    email: str
    phone: str


class AdminProfileUpdate(BaseModel):
    firstName: str | None = Field(default=None, min_length=1, max_length=80)
    lastName: str | None = Field(default=None, min_length=1, max_length=80)
    phone: str | None = Field(default=None, max_length=32)


class AdminStatsOut(BaseModel):
    totalUsers: int
    verifiedUsers: int
    unverifiedUsers: int
    totalSalaryPaidKobo: int
    pendingVerificationUsers: int
    usersPaidCount: int


class AdminUserRow(BaseModel):
    id: str
    fullName: str
    email: str
    kycStatus: str
    createdAt: str
    salaryAccountNumber: str | None
    payInEligible: bool
    payInIneligibleReason: str | None
    country: str
    kycIdType: str | None
    bankName: str
    maskedAccountNumber: str | None
    totalPaidKobo: int
    monthlySalaryKobo: int
    expectedPaydayDay: int


class AdminUserList(BaseModel):
    items: list[AdminUserRow]
    total: int
    page: int
    pageSize: int


class AdminTransactionOut(BaseModel):
    id: str
    reference: str
    providerReference: str | None
    kind: str
    status: str
    amountKobo: int
    userId: str
    userName: str
    userEmail: str
    note: str
    destinationLabel: str
    category: str
    signedDisplayKobo: int
    createdAt: str


class AdminTransactionList(BaseModel):
    items: list[AdminTransactionOut]
    total: int
    page: int
    pageSize: int


class AdminSalaryAccountOut(BaseModel):
    accountNumber: str
    balanceKobo: int


class AdminRuleOut(BaseModel):
    id: str
    name: str
    priority: int
    ruleType: str
    value: int
    destinationType: str
    destinationLabel: str
    status: str
    allocatedThisMonthKobo: int
    createdAt: str


class AdminExecutionOut(BaseModel):
    id: str
    triggerType: str
    payCycle: str
    salaryAmountKobo: int
    totalWalletsKobo: int
    totalBeneficiariesKobo: int
    remainingKobo: int
    status: str
    createdAt: str
    items: list[PlanLineOut]  # the per-rule breakdown, as snapshotted when the run happened


class AdminUserDetail(BaseModel):
    user: AdminUserRow
    phone: str
    country: str
    employerName: str
    kycIdType: str | None
    kycLast4: str | None
    salaryAccount: AdminSalaryAccountOut | None
    salaryTransactions: list[AdminTransactionOut]
    activity: list[AdminTransactionOut]
    kycSubmittedAt: str | None
    kycReason: str | None
    wallets: list[WalletOut]
    beneficiaries: list[dict]
    rules: list[AdminRuleOut]
    executions: list[AdminExecutionOut]  # most recent first


class AdminPayInRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    userId: str
    # Whole kobo only; capped like the customer-side simulation so a typo cannot create an absurd balance.
    amountKobo: StrictInt = Field(gt=0, le=10_000_000_000)


class AdminPayInPreview(BaseModel):
    userId: str
    userName: str
    eligible: bool
    ineligibleReason: str | None
    bankName: str
    accountNumber: str | None
    accountName: str
    salaryBalanceKobo: int
    rules: list[AdminRuleOut]  # the rules that will run, in execution order


class AdminPayInOut(BaseModel):
    id: str
    adminId: str
    adminName: str
    userId: str
    userName: str
    amountKobo: int
    reference: str
    environment: str
    status: str  # CONFIRMED | DUPLICATE
    splitResult: str | None
    transactionId: str | None
    executionId: str | None
    createdAt: str
    execution: AdminExecutionOut | None = None  # filled on the detail view


class AdminPayInList(BaseModel):
    items: list[AdminPayInOut]
    total: int
    page: int
    pageSize: int


class ForgotPasswordIn(BaseModel):
    email: str = Field(max_length=320)


class AdminResetPasswordIn(BaseModel):
    email: str = Field(max_length=320)
    code: str = Field(pattern=r"^\d{6}$")
    newPassword: str = Field(min_length=12, max_length=128)
    confirmPassword: str = Field(min_length=12, max_length=128)


class ReconciliationFindingOut(BaseModel):
    kind: str
    severity: str
    message: str
    reference: str | None


class ReconciliationOut(BaseModel):
    ok: bool
    checkedAt: str
    journalEntriesChecked: int
    payoutsChecked: int
    providerChecked: int
    providerAvailable: bool
    findings: list[ReconciliationFindingOut]
