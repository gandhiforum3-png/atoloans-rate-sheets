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

    # Shared secret callers (atoloan-backend, dealer-hub-backend) send as
    # X-Service-Token. Empty = every /rate-sheets route refuses (fail closed).
    service_token: str = ""

    # Largest PDF accepted per file
    max_rate_sheet_bytes: int = 20 * 1024 * 1024

    # Swagger UI / OpenAPI schema — on for local dev only
    enable_docs: bool = False

    model_config = SettingsConfigDict(
        env_file=str(_ENV_FILE) if _ENV_FILE.exists() else None,
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()
