from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, StrictInt


class SimulatePayInRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Whole kobo only; capped so a typo cannot create an absurd balance (NGN 100,000,000).
    amountKobo: StrictInt = Field(gt=0, le=10_000_000_000)


class SimulatePayInResponse(BaseModel):
    transactionId: str
    reference: str
    amountKobo: int
    salaryBalanceKobo: int
    source: str
    duplicate: bool
    autoSplit: "AutoSplitOut | None" = None


class AutoSplitOut(BaseModel):
    executionId: str | None
    status: str | None
    result: str
