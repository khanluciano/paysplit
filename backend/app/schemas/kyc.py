from pydantic import BaseModel


class KycStartResponse(BaseModel):
    sessionId: str
    verificationUrl: str
    status: str


class KycStatusResponse(BaseModel):
    status: str
    tierLabel: str
    idType: str | None = None
    last4: str | None = None
    reason: str | None = None
    nextStep: str
