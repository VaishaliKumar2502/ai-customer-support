import asyncio
import logging
from time import monotonic

from app.ai.quota_store import (
    PostgresQuotaStore,
    QuotaStorageUnavailable,
)
from app.config import settings

logger = logging.getLogger(__name__)


class QuotaDeferred(RuntimeError):
    """A request must be deferred due to quota limits."""

    def __init__(
        self,
        model_id: str,
        reason: str,
        retry_after: float | None,
    ):

        self.model_id = model_id
        self.reason = reason
        self.retry_after = retry_after

        super().__init__(f"Quota admission denied: {reason}")


class PostgresQuotaController:
    def __init__(
        self,
        store=None,
        max_wait_seconds: float | None = None,
    ):

        self.store = store if store is not None else PostgresQuotaStore()

        self.max_wait_seconds = (
            max_wait_seconds
            if max_wait_seconds is not None
            else settings.ai_rate_limit_max_wait_seconds
        )

        if self.max_wait_seconds < 0:
            raise ValueError("max_wait_seconds cannot be negative")

    async def acquire(
        self,
        model_id: str,
        input_tokens: int,
    ) -> None:

        started = monotonic()

        # Even with a zero waiting budget, permit
        # one bounded database admission check.

        timeout_seconds = (
            self.max_wait_seconds
            if self.max_wait_seconds > 0
            else settings.ai_quota_db_timeout_seconds
        )

        deadline = started + timeout_seconds

        stage = "reservation"
        try:
            async with asyncio.timeout(timeout_seconds):
                while True:
                    stage = "reservation"
                    decision = await self.store.reserve(
                        model_id,
                        input_tokens,
                    )

                    if decision.admitted:
                        logger.info(
                            "ai_quota_admitted "
                            "model=%s input_tokens=%d "
                            "wait_seconds=%.3f",
                            model_id,
                            input_tokens,
                            monotonic() - started,
                        )

                        return

                    delay = decision.retry_after

                    remaining = deadline - monotonic()

                    if (
                        decision.reason
                        in {
                            "daily-quota",
                            "request-too-large",
                        }
                        or self.max_wait_seconds == 0
                        or delay is None
                        or remaining <= 0
                        or max(0.01, delay) >= remaining
                    ):
                        logger.warning(
                            "ai_quota_deferred model=%s reason=%s retry_after=%s",
                            model_id,
                            decision.reason,
                            delay,
                        )

                        raise QuotaDeferred(
                            model_id=model_id,
                            reason=decision.reason,
                            retry_after=delay,
                        )

                    logger.info(
                        "ai_quota_wait model=%s reason=%s wait_seconds=%.3f",
                        model_id,
                        decision.reason,
                        delay,
                    )

                    stage = "quota-wait"
                    await asyncio.sleep(max(0.01, delay))

        except QuotaStorageUnavailable as error:
            logger.warning(
                "ai_quota_storage_unavailable model=%s reason=%s elapsed_seconds=%.3f",
                model_id,
                error.reason,
                monotonic() - started,
            )
            raise
        except TimeoutError as error:
            logger.warning(
                "ai_quota_admission_timeout model=%s stage=%s elapsed_seconds=%.3f",
                model_id,
                stage,
                monotonic() - started,
            )

            raise QuotaDeferred(
                model_id=model_id,
                reason="admission-timeout",
                retry_after=None,
            ) from error


shared_quota_controller = PostgresQuotaController()
