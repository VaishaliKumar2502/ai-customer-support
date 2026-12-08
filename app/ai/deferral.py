
import math

from dataclasses import dataclass

from app.config import settings

from app.ai.quota_controller import QuotaDeferred
from app.ai.quota_store import QuotaStorageUnavailable


@dataclass(frozen=True)
class DeferralPlan:

    reason: str

    delay_seconds: int


def calculate_deferral_delay(
    retry_after: float | None,
) -> int:
    """Calculate a safe delay before processing again."""

    if (
        retry_after is None
        or not math.isfinite(retry_after)
        or retry_after < 0
    ):

        retry_after = (
            settings.ai_deferral_default_seconds
        )

    return max(
        settings.ai_deferral_min_seconds,
        math.ceil(
            retry_after
            + settings.ai_deferral_buffer_seconds
        ),
    )


def build_deferral_plan(
    error: Exception,
) -> DeferralPlan | None:
    """Convert temporary quota failures into retry plans."""

    if isinstance(error, QuotaDeferred):

        # Oversized input cannot become smaller
        # simply by waiting.
        if error.reason == "request-too-large":
            return None

        return DeferralPlan(
            reason=error.reason,
            delay_seconds=calculate_deferral_delay(
                error.retry_after
            ),
        )

    if isinstance(
        error,
        QuotaStorageUnavailable,
    ):

        return DeferralPlan(
            reason="quota-storage-unavailable",
            delay_seconds=calculate_deferral_delay(
                settings.ai_quota_storage_retry_seconds
            ),
        )

    return None
