"""Validated server-only configuration; unsafe production combinations fail closed."""

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(ROOT.parent / ".env", ROOT / ".env"),
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )
    environment: Literal["development", "test", "production"] = "development"
    database_url: str = "postgresql+asyncpg://dailyhub@localhost:5432/dailyhub"
    redis_url: str = "redis://localhost:6379/0"
    auth_secret: SecretStr
    frontend_url: str = "http://localhost:3000"
    allowed_origins: list[str] = ["http://localhost:3000"]
    trusted_hosts: list[str] = ["localhost", "127.0.0.1", "backend", "testserver"]
    cookie_secure: bool = False
    session_lifetime_seconds: int = Field(default=604800, ge=300, le=2592000)
    google_client_id: str = ""
    google_client_secret: SecretStr = SecretStr("")
    google_redirect_url: str = "http://localhost:3000/api/v1/auth/google/callback"
    openai_api_key: SecretStr = SecretStr("")
    openai_model: str = "gpt-4.1-mini"
    allowed_models: list[str] = ["gpt-4.1-mini"]
    embedding_model: str = "text-embedding-3-small"
    embedding_dimensions: int = Field(default=1536, ge=1536, le=1536)
    ai_mode: Literal["openai", "mock", "disabled"] = "disabled"
    ai_daily_token_limit: int = Field(default=100000, ge=1)
    ai_daily_budget_usd: float = Field(default=2.0, gt=0, allow_inf_nan=False)
    ai_input_cost_per_million: float = Field(default=0.4, ge=0, allow_inf_nan=False)
    ai_output_cost_per_million: float = Field(default=1.6, ge=0, allow_inf_nan=False)
    max_upload_mb: int = Field(default=10, ge=1, le=100)
    storage_dir: Path = ROOT / "storage"
    celery_task_always_eager: bool = False
    ai_timeout_seconds: float = Field(default=45, gt=0, le=180)
    ai_max_output_tokens: int = Field(default=1500, ge=64, le=16384)
    auth_rate_limit_per_minute: int = Field(default=15, ge=1, le=100)

    @model_validator(mode="after")
    def secure_configuration(self):
        secret = self.auth_secret.get_secret_value()
        if len(secret) < 32 or secret.lower().startswith(("change", "replace", "your_")):
            raise ValueError(
                "AUTH_SECRET must be a generated random secret of at least 32 characters."
            )
        for origin in self.allowed_origins:
            parsed = urlsplit(origin)
            if (
                parsed.scheme not in ("http", "https")
                or not parsed.netloc
                or parsed.path
                or parsed.query
                or parsed.fragment
                or "*" in origin
            ):
                raise ValueError(
                    "ALLOWED_ORIGINS must contain exact http(s) origins without paths or wildcards."
                )
        if not self.allowed_origins or self.frontend_url.rstrip("/") not in self.allowed_origins:
            raise ValueError("FRONTEND_URL must be included in ALLOWED_ORIGINS.")
        if not self.trusted_hosts or any("*" in host for host in self.trusted_hosts):
            raise ValueError("TRUSTED_HOSTS must contain explicit hostnames, without wildcards.")
        if bool(self.google_client_id) != bool(self.google_client_secret.get_secret_value()):
            raise ValueError(
                "Configure both GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET, or neither."
            )
        if not self.allowed_models or self.openai_model not in self.allowed_models:
            raise ValueError("OPENAI_MODEL must be in the nonempty ALLOWED_MODELS list.")
        if self.database_url.startswith("sqlite") and self.environment != "test":
            raise ValueError(
                "SQLite is supported only for isolated tests; use PostgreSQL otherwise."
            )
        if self.celery_task_always_eager and self.environment != "test":
            raise ValueError("Eager background jobs are supported only in isolated tests.")
        if self.environment == "production":
            if not self.cookie_secure or any(
                not origin.startswith("https://") for origin in self.allowed_origins
            ):
                raise ValueError("Production requires secure cookies and HTTPS origins.")
            if self.ai_mode == "mock":
                raise ValueError("AI_MODE=mock is forbidden in production.")
            if not self.database_url.startswith("postgresql+asyncpg://"):
                raise ValueError("Production requires PostgreSQL with asyncpg.")
            if self.google_client_id and not self.google_redirect_url.startswith("https://"):
                raise ValueError("Production Google OAuth requires an HTTPS callback URL.")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
