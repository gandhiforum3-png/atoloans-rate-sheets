"""
Settings for the rate sheet service.

Loaded from environment variables (Kubernetes ConfigMap / secrets in deployed
environments) and, for local development only, a .env file in the repo root.
"""
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    # PostgreSQL — the same database atoloan-backend uses. DATABASE_URL wins when set.
    database_url: str = ""
    pghost: str = "localhost"
    pgport: int = 5432
    pguser: str = ""
    pgpassword: str = ""
    pgdatabase: str = "atoloan"

    # Claude, for PDF → structured rate sheet
    anthropic_api_key: str = ""

    # Service-to-service tokens (app/core/security.py). TOKEN_FROM_BACKEND: what
    # atoloan-backend sends here (atoloan/<env>/backend-to-rate-sheets). With
    # neither it nor SERVICE_TOKEN set, every /rate-sheets route refuses (fail closed).
    token_from_backend: str = ""
    # Old shared secret, from before per-caller tokens: sent where a target's own
    # token is unset, and accepted (with a warning) while ACCEPT_SHARED_SERVICE_TOKEN
    # is true. Turn that off, then delete SERVICE_TOKEN, once the warnings stop.
    service_token: str = ""
    accept_shared_service_token: bool = True

    # Largest PDF accepted per file
    max_rate_sheet_bytes: int = 20 * 1024 * 1024

    # Swagger UI / OpenAPI schema — on for local dev only
    enable_docs: bool = False

    @property
    def inbound_service_tokens(self) -> dict[str, str]:
        """Caller name -> the token it sends here."""
        return {"backend": self.token_from_backend}

    model_config = SettingsConfigDict(
        env_file=str(_ENV_FILE) if _ENV_FILE.exists() else None,
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
