from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


BACKEND_DIR = Path(__file__).resolve().parents[2]


SANDBOX_ENVS = {"development", "dev", "local", "test", "testing", "sandbox"}


def sandbox_endpoints_enabled(settings) -> bool:
    """Fake-money endpoints (simulated pay-ins) are allow-listed, never "everything except production"."""
    return str(settings.app_env).strip().lower() in SANDBOX_ENVS


class Settings(BaseSettings):
    app_env: str = "production"  # fail closed: a deploy that forgets APP_ENV must NOT expose sandbox-only endpoints
    frontend_url: str = "http://localhost:5173"
    database_url: str = "postgresql://localhost/paysplit"
    jwt_secret_key: str = ""
    jwt_expiry_minutes: int = 30
    otp_expiry_minutes: int = 10
    email_provider: str = "brevo"
    email_from: str = ""
    brevo_api_key: str = ""
    brevo_base_url: str = "https://api.brevo.com/v3"
    rate_limit_storage_uri: str = "memory://"
    paystack_secret_key: str = ""
    allow_live_transfers: bool = False  # real-money guard: transfers only run with a sk_test_ key unless this is true
    paystack_dva_bank: str = ""  # blank = auto: "test-bank" for sk_test_ keys, "wema-bank" otherwise
    kyc_provider: str = "didit"
    didit_workflow_id: str = ""
    didit_api_key: str = ""
    didit_base_url: str = "https://verification.didit.me"
    didit_webhook_secret: str = ""
    app_store_url: str = ""
    max_single_transfer_kobo: int = 500_000_000  # NGN 5,000,000: verified-tier cap on one bank transfer
    sentry_dsn: str = ""
    sentry_traces_sample_rate: float = 0.0
    log_level: str = "INFO"
    scheduler_enabled: bool = True
    scheduler_interval_minutes: int = 15
    google_play_url: str = ""

    @property
    def transfers_allowed(self) -> bool:
        key = self.paystack_secret_key.strip()
        return bool(key) and (key.startswith("sk_test_") or self.allow_live_transfers)

    @property
    def dva_preferred_bank(self) -> str:
        if self.paystack_dva_bank.strip():
            return self.paystack_dva_bank.strip()
        return "test-bank" if self.paystack_secret_key.startswith("sk_test_") else "wema-bank"

    @property
    def sqlalchemy_database_url(self) -> str:
        if self.database_url.startswith("postgresql://"):
            return self.database_url.replace(
                "postgresql://", "postgresql+psycopg://", 1
            )
        return self.database_url

    model_config = SettingsConfigDict(
        env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
