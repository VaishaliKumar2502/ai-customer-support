
import math

from pydantic_ai.exceptions import (
    ModelRateLimitError,
)

from app.config import settings


def get_cooldown_seconds(
    error: Exception,
) -> float | None:
    """Determine a shared cooldown for provider rate-limit errors."""

    if not isinstance(
        error,
        ModelRateLimitError,
    ):

        return None

    retry_after = getattr(
        error,
        "retry_after",
        None,
    )

    if (
        isinstance(retry_after, (int, float))

        and math.isfinite(retry_after)

        and retry_after > 0
    ):

        return float(retry_after)

    return float(
        settings.ai_provider_cooldown_seconds
    )
