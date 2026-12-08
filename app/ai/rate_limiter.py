import asyncio
import logging

from collections import deque
from collections.abc import Awaitable, Callable
from threading import Lock
from time import monotonic
from typing import Any

from pydantic_ai import ModelRequestContext, RunContext

from pydantic_ai.capabilities import (
    AbstractCapability,
    CapabilityOrdering,
)

from pydantic_ai.messages import ModelResponse

from app.ai.provider_cooldown import get_cooldown_seconds
from app.ai.quota_controller import shared_quota_controller
from app.ai.token_estimator import estimate_input_tokens
from app.config import settings


logger = logging.getLogger(__name__)

class SlidingWindowRateLimiter:
    """Process-local, model-specific request admission control."""

    def __init__(
        self,
        max_requests: int,
        window_seconds: float = 60.0,
        *,
        clock: Callable[[], float] = monotonic,
        sleep: Callable[
            [float], Awaitable[None]
        ] = asyncio.sleep,
    ):

        if max_requests < 1:

            raise ValueError(
                "max_requests must be at least 1"
            )

        if window_seconds <= 0:

            raise ValueError(
                "window_seconds must be positive"
            )

        self.max_requests = max_requests

        self.window_seconds = window_seconds

        self._clock = clock

        self._sleep = sleep

        self._requests: dict[
            str, deque[float]
        ] = {}

        self._lock = Lock()

    async def acquire(
        self,
        model_id: str,
    ) -> float:
        """Wait for capacity and return the admission timestamp."""

        while True:

            with self._lock:

                now = self._clock()

                timestamps = (
                    self._requests.setdefault(
                        model_id,
                        deque(),
                    )
                )

                cutoff = (
                    now - self.window_seconds
                )

                while (
                    timestamps
                    and timestamps[0] <= cutoff
                ):

                    timestamps.popleft()

                if (
                    len(timestamps)
                    < self.max_requests
                ):

                    timestamps.append(now)

                    return now

                wait_seconds = max(
                    0.0,
                    timestamps[0]
                    + self.window_seconds
                    - now,
                )

            logger.info(
                "ai_rate_limit_wait model=%s "
                "wait_seconds=%.3f",
                model_id,
                wait_seconds,
            )

            await self._sleep(wait_seconds)

# Both classifier and support agents share this limiter
# within the same application process.
shared_rate_limiter = SlidingWindowRateLimiter(
    max_requests=settings.ai_requests_per_minute,
    window_seconds=(
        settings.ai_rate_limit_window_seconds
    ),
)


class RateLimitCapability(AbstractCapability[Any]):
    """Apply quota admission and provider cooldown per model attempt."""

    def __init__(
        self,
        limiter: SlidingWindowRateLimiter | None = None,
        quota_controller=None,
        token_estimator=None,
    ):

        self.limiter = limiter

        self.quota_controller = (
            quota_controller
            if quota_controller is not None
            else shared_quota_controller
        )

        self.token_estimator = (
            token_estimator
            if token_estimator is not None
            else estimate_input_tokens
        )

    def get_ordering(self) -> CapabilityOrdering:
        """Observe errors before outer retry/fallback handlers."""

        return CapabilityOrdering(
            position="innermost",
        )

    async def prepare_model_request(
        self,
        ctx: RunContext[Any],
        request_context: ModelRequestContext,
    ) -> ModelRequestContext:

        model_id = request_context.model.model_id

        # Explicitly injected limiter for isolated tests.
        if self.limiter is not None:

            await self.limiter.acquire(
                model_id
            )

            return request_context

        if settings.ai_quota_backend == "postgres":

            input_tokens = self.token_estimator(
                request_context
            )

            await self.quota_controller.acquire(
                model_id,
                input_tokens,
            )

        else:

            await shared_rate_limiter.acquire(
                model_id
            )

        return request_context

    async def on_model_request_error(
        self,
        ctx: RunContext[Any],
        *,
        request_context: ModelRequestContext,
        error: Exception,
    ) -> ModelResponse:
        """Record provider cooldown before retry or fallback."""

        if (
            self.limiter is None
            and settings.ai_quota_backend == "postgres"
        ):

            seconds = get_cooldown_seconds(
                error
            )

            if seconds is not None:

                model_id = (
                    request_context.model.model_id
                )

                await self.quota_controller.store.set_cooldown(
                    model_id,
                    seconds,
                )

                logger.warning(
                    "ai_provider_cooldown "
                    "model=%s seconds=%.3f",
                    model_id,
                    seconds,
                )

        # Propagate the original provider error.
        # Outer capabilities decide retry/fallback.
        raise error

    
    async def after_model_request(
        self,
        ctx: RunContext[Any],
        *,
        request_context: ModelRequestContext,
        response: ModelResponse,
    ) -> ModelResponse:
        """Compare estimated and reported input token usage."""

        if (
            self.limiter is not None
            or settings.ai_quota_backend != "postgres"
        ):
            return response

        try:
            actual = response.usage.input_tokens

            # Do not estimate again when the provider
            # has not reported meaningful token usage.
            if actual is None or actual <= 0:
                return response

            estimated = self.token_estimator(
                request_context
            )

            ratio = estimated / actual

            logger.info(
                "ai_token_usage "
                "model=%s "
                "estimated_input_tokens=%d "
                "actual_input_tokens=%d "
                "reservation_ratio=%.3f",
                request_context.model.model_id,
                estimated,
                actual,
                ratio,
            )

            if actual > estimated:
                logger.warning(
                    "ai_token_underestimated "
                    "model=%s "
                    "estimated=%d actual=%d",
                    request_context.model.model_id,
                    estimated,
                    actual,
                )

        except Exception as error:

            # Failure to record observability information
            # must not invalidate a successful model response.
            logger.warning(
                "ai_token_measurement_failed "
                "error_type=%s",
                type(error).__name__,
            )

        return response
