from pydantic import AliasChoices, BaseModel, ConfigDict, EmailStr, Field, field_validator, model_validator


class RegisterRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    full_name: str = Field(min_length=1, max_length=160, validation_alias=AliasChoices("fullName", "full_name"))
    email: EmailStr
    password: str = Field(min_length=12, max_length=128)
    password_confirmation: str = Field(
        min_length=12,
        max_length=128,
        validation_alias=AliasChoices("confirmPassword", "password_confirmation"),
    )

    @field_validator("full_name")
    @classmethod
    def trim_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("full_name must not be blank")
        return value

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return value.strip().lower()

    @model_validator(mode="after")
    def passwords_match(self):
        if self.password != self.password_confirmation:
            raise ValueError("password and password_confirmation must match")
        return self


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return value.strip().lower()


class VerifyEmailRequest(BaseModel):
    email: EmailStr
    code: str = Field(pattern=r"^\d{6}$")

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return value.strip().lower()


class ResendVerificationRequest(BaseModel):
    email: EmailStr

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return value.strip().lower()


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    full_name: str
    email: EmailStr
    is_email_verified: bool


class AuthResponse(BaseModel):
    accessToken: str
    user: UserResponse


class LoginResponse(BaseModel):
    """Either a session (accessToken + user) or, when the account has MFA on, a challenge to complete first."""

    accessToken: str | None = None
    user: UserResponse | None = None
    mfaRequired: bool | None = None
    challengeId: str | None = None


class MfaVerifyRequest(BaseModel):
    challengeId: str = Field(min_length=1, max_length=64)
    code: str = Field(pattern=r"^\d{6}$")


class MfaChallengeOut(BaseModel):
    challengeId: str


class MfaConfirmRequest(BaseModel):
    challengeId: str = Field(min_length=1, max_length=64)
    code: str = Field(pattern=r"^\d{6}$")


class MessageResponse(BaseModel):
    message: str


class NotificationChannelPrefs(BaseModel):
    salaryReceived: bool = True
    splitCompleted: bool = True
    ruleSkipped: bool = True
    weeklySummary: bool = False


class NotificationPrefsSchema(BaseModel):
    push: NotificationChannelPrefs
    sms: NotificationChannelPrefs
    email: NotificationChannelPrefs


class UserProfileOut(BaseModel):
    id: str
    accountCode: str
    firstName: str
    lastName: str
    email: EmailStr
    country: str
    phone: str
    memberSince: str
    kycStatus: str
    kycIdType: str | None = None
    kycLast4: str | None = None
    tierLabel: str
    dvaBankName: str
    dvaAccountNumber: str
    dvaAccountName: str
    dvaStatus: str = "NOT_REQUESTED"  # NOT_REQUESTED | ACTIVE | FAILED
    employerName: str
    monthlySalaryKobo: int
    expectedPaydayDay: int
    onboardingWizardCompleted: bool
    mfaEnabled: bool = False


class ProfileUpdateRequest(BaseModel):
    firstName: str | None = Field(default=None, min_length=1, max_length=80)
    lastName: str | None = Field(default=None, min_length=1, max_length=80)
    country: str | None = Field(default=None, pattern=r"^[A-Za-z]{2}$")  # ISO 3166-1 alpha-2
    phone: str | None = Field(default=None, max_length=32)
    employerName: str | None = Field(default=None, max_length=160)
    monthlySalaryKobo: int | None = Field(default=None, ge=0, le=10_000_000_000_000)
    expectedPaydayDay: int | None = Field(default=None, ge=1, le=31)
    onboardingWizardCompleted: bool | None = None


class ChangePasswordRequest(BaseModel):
    currentPassword: str = Field(min_length=1, max_length=128)
    newPassword: str = Field(min_length=12, max_length=128)


class NotificationOut(BaseModel):
    id: str
    title: str
    body: str
    createdAt: str
    read: bool
    linkTo: str | None = None


class BootstrapResponse(BaseModel):
    user: UserProfileOut
    salaryBalanceKobo: int
    wallets: list[dict]
    beneficiaries: list[dict]
    rules: list[dict]
    transactions: list[dict]
    notifications: list[NotificationOut]
    notificationPrefs: NotificationPrefsSchema


class ForgotPasswordRequest(BaseModel):
    email: EmailStr

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return value.strip().lower()


class ResetPasswordRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    email: EmailStr
    code: str = Field(pattern=r"^\d{6}$")
    newPassword: str = Field(min_length=12, max_length=128)
    confirmPassword: str = Field(min_length=12, max_length=128)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return value.strip().lower()

    @model_validator(mode="after")
    def passwords_match(self):
        if self.newPassword != self.confirmPassword:
            raise ValueError("newPassword and confirmPassword must match")
        return self


class CloseAccountRequest(BaseModel):
    password: str = Field(min_length=1, max_length=128)
