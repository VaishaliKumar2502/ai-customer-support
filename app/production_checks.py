
from urllib.parse import urlsplit

from app.config import settings


def validate_production_configuration():

    problems = []

    if not settings.ai_rate_limit_enabled:

        problems.append(
            "AI rate limiting must be enabled"
        )

    if settings.ai_quota_backend != "postgres":

        problems.append(
            "Production requires persistent quota storage"
        )

    if not settings.ai_quota_namespace.strip():

        problems.append(
            "AI quota namespace must not be empty"
        )

    if settings.ai_requests_per_minute > 15:

        problems.append(
            "RPM budget exceeds configured provider quota"
        )

    if settings.ai_tokens_per_minute > 250_000:

        problems.append(
            "TPM budget exceeds configured provider quota"
        )

    if settings.ai_requests_per_day > 500:

        problems.append(
            "Daily budget exceeds configured provider quota"
        )

    if (
        settings.ai_rate_limit_window_seconds
        < 60
    ):

        problems.append(
            "Production quota window must be at least 60 seconds"
        )

    if (
        settings.worker_lease_seconds
        <= settings.ai_workflow_timeout_seconds
    ):

        problems.append(
            "Worker lease must exceed AI workflow deadline"
        )

    if (
        settings.ai_quota_retention_days * 86400
        <= settings.ai_rate_limit_window_seconds
    ):

        problems.append(
            "Quota retention must exceed quota window"
        )

    try:

        database = urlsplit(
            settings.database_url
        )

        if database.scheme not in {
            "postgres",
            "postgresql",
        }:

            problems.append(
                "Invalid PostgreSQL URL scheme"
            )

        if not database.hostname:

            problems.append(
                "PostgreSQL hostname is missing"
            )

    except ValueError:

        problems.append(
            "Invalid PostgreSQL connection URL"
        )

    if problems:

        raise RuntimeError(
            "Production configuration is unsafe:\n"
            + "\n".join(
                f"- {problem}"
                for problem in problems
            )
        )
