from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from pydantic import Field
from pydantic_settings import BaseSettings

# Load the project environment file.
# Existing environment variables take precedence.
PROJECT_ROOT = Path(__file__).resolve().parents[1]

load_dotenv(PROJECT_ROOT / ".env")


class Settings(BaseSettings):
    # Gmail configuration
    google_client_id: str
    google_client_secret: str
    google_refresh_token: str

    # Supabase configuration
    database_url: str

    # Primary AI models
    classifier_model: str = "google:gemini-3.5-flash-lite"
    agent_model: str = "google:gemini-3.5-flash-lite"

    # Fallback AI models
    classifier_fallback_model: str = "google:gemini-3.1-flash-lite"

    agent_fallback_model: str = "google:gemini-3.1-flash-lite"

    ai_workflow_timeout_seconds: float = Field(
        default=180.0,
        gt=0,
    )

    # AI resilience configuration
    ai_fallback_enabled: bool = True

    ai_max_attempts: int = Field(
        default=2,
        ge=1,
        le=5,
    )

    ai_initial_delay_seconds: float = Field(
        default=2,
        gt=0,
    )

    ai_max_delay_seconds: float = Field(
        default=15,
        gt=0,
    )

    ai_request_timeout_seconds: float = Field(
        default=30,
        gt=0,
    )

    ai_run_timeout_seconds: float = Field(
        default=120,
        gt=0,
    )

    ai_request_limit: int = Field(
        default=10,
        ge=1,
    )

    # API admission control
    ai_rate_limit_enabled: bool = True

    ai_requests_per_minute: int = Field(
        default=12,
        ge=1,
    )

    ai_tokens_per_minute: int = Field(
        default=200_000,
        ge=1,
    )

    ai_requests_per_day: int = Field(
        default=400,
        ge=1,
    )

    ai_rate_limit_window_seconds: float = Field(
        default=60.0,
        gt=0,
    )

    ai_rate_limit_max_wait_seconds: float = Field(
        default=15.0,
        ge=0,
    )

    ai_quota_db_timeout_seconds: int = Field(
        default=5,
        ge=1,
    )

    ai_quota_namespace: str = "harbor-pine-gemini"

    # Keep the previously verified implementation
    # available during migration.
    ai_quota_backend: Literal["memory", "postgres"] = "memory"

    # Poller configuration
    poll_interval_seconds: int = 60

    # Dashboard configuration
    dashboard_username: str = "admin"
    dashboard_password: str = ""

    # Technical email deferral

    ai_deferral_min_seconds: int = Field(
        default=30,
        ge=1,
    )

    ai_deferral_default_seconds: int = Field(
        default=60,
        ge=1,
    )

    ai_deferral_buffer_seconds: int = Field(
        default=5,
        ge=0,
    )

    ai_quota_storage_retry_seconds: int = Field(
        default=120,
        ge=1,
    )

    # Synchronous database I/O (direct connection or session pooler).
    db_connect_timeout_seconds: int = Field(default=5, ge=2, le=60)
    db_statement_timeout_seconds: int = Field(default=15, ge=1, le=120)
    db_lock_timeout_seconds: int = Field(default=5, ge=1, le=120)

    # Email worker ownership
    worker_lease_seconds: int = Field(
        default=900,
        ge=60,
    )

    worker_recovery_batch_size: int = Field(
        default=100,
        ge=1,
        le=1000,
    )

    # Provider cooldown
    ai_provider_cooldown_seconds: int = Field(
        default=60,
        ge=1,
    )

    # Quota history retention
    ai_quota_retention_days: int = Field(
        default=7,
        ge=3,
    )


settings = Settings()
