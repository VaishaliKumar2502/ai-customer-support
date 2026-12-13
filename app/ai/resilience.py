import logging
import math
import re
from dataclasses import dataclass
from time import perf_counter
from typing import Any

from pydantic_ai import Agent, ModelRequestContext, RunContext
from pydantic_ai.capabilities import (
    TRANSIENT_MODEL_ERRORS,
    ModelFallback,
    RetryOnModelErrors,
)
from pydantic_ai.exceptions import (
    ContentFilterError,
    FallbackExceptionGroup,
    ModelAPIError,
    ModelQuotaExceededError,
    ModelRequestTimeout,
    RunTimedOut,
    UnexpectedModelBehavior,
    UsageLimitExceeded,
)
from pydantic_ai.messages import ModelResponse
from pydantic_ai.usage import UsageLimits

from app.ai.quota_controller import QuotaDeferred
from app.ai.rate_limiter import RateLimitCapability
from app.config import settings

logger = logging.getLogger(__name__)


class AIServiceUnavailable(RuntimeError):
    """Raised when AI processing cannot safely complete."""


class ModelOutputUnavailable(AIServiceUnavailable):
    """SDK reported unexpected output; not necessarily an isolated validation failure."""


# Temporary errors are retried.
RETRY_ERRORS = TRANSIENT_MODEL_ERRORS


# Temporary errors can trigger fallback after retries.
# Exhausted quota and request deadlines trigger fallback
# without unnecessarily retrying the same model.
FALLBACK_ERRORS = (
    *TRANSIENT_MODEL_ERRORS,
    ModelQuotaExceededError,
    ModelRequestTimeout,
)


# These are model-keyed denials in the current PostgreSQL schema.
# Admission timeouts and oversized requests must not trigger fallback.
MODEL_QUOTA_REASONS = frozenset({"rpm", "tpm", "cooldown", "daily-quota"})


def is_model_quota_denial(error: Exception) -> bool:
    return isinstance(error, QuotaDeferred) and error.reason in MODEL_QUOTA_REASONS


@dataclass(init=False)
class QuotaAwareModelFallback(ModelFallback[Any]):
    """Route pre-provider admission denials through the SDK fallback chain."""

    admission: RateLimitCapability

    def __init__(self, fallback_model, admission: RateLimitCapability):
        super().__init__(
            fallback_model,
            fallback_on=[*FALLBACK_ERRORS, is_model_quota_denial],
        )
        self.admission = admission

    async def prepare_model_request(
        self,
        ctx: RunContext[Any],
        request_context: ModelRequestContext,
    ) -> ModelRequestContext:
        request_context = await super().prepare_model_request(ctx, request_context)
        try:
            await self.admission.admit(request_context)
        except QuotaDeferred as error:
            if not is_model_quota_denial(error):
                raise

            logger.info(
                "ai_quota_fallback_candidate model=%s reason=%s retry_after=%s",
                error.model_id,
                error.reason,
                error.retry_after,
            )
            # Preparation errors do not automatically enter the SDK's error
            # hooks. Explicitly let ModelFallback advance its per-run chain.
            # This raises RetryModelRequest or FallbackExceptionGroup; no
            # denied provider request is sent.
            await super().on_model_request_error(
                ctx, request_context=request_context, error=error
            )
            raise RuntimeError("Unexpected recovery from quota admission denial")

        return request_context


def quota_deferral_from_group(error: FallbackExceptionGroup) -> QuotaDeferred | None:
    """Preserve temporary local quota failures when the fallback chain ends."""
    failures = error.exceptions
    if not any(is_model_quota_denial(item) for item in failures):
        return None
    if not all(
        is_model_quota_denial(item) or isinstance(item, FALLBACK_ERRORS)
        for item in failures
    ):
        return None

    # Local reservations are model-specific, so retry when the earliest
    # candidate might be available. For mixed provider failures, conservatively
    # honor the longest delay because provider quota scope may be shared.
    # Missing hints use the existing default.
    delays = []
    for item in failures:
        delay = getattr(item, "retry_after", None)
        if not isinstance(delay, (int, float)) or not math.isfinite(delay) or delay < 0:
            delay = settings.ai_deferral_default_seconds
        delays.append(delay)

    delay = (
        min(delays)
        if all(is_model_quota_denial(item) for item in failures)
        else max(delays)
    )
    return QuotaDeferred("fallback-chain", "model-quota-unavailable", delay)


def build_capabilities(fallback_model):
    """Build shared production resilience capabilities."""

    capabilities = [
        RetryOnModelErrors(
            retry_on=RETRY_ERRORS,
            max_attempts=settings.ai_max_attempts,
            initial_delay=(settings.ai_initial_delay_seconds),
            max_delay=(settings.ai_max_delay_seconds),
        )
    ]

    fallback_enabled = bool(settings.ai_fallback_enabled and fallback_model)
    quota_aware_fallback = fallback_enabled and settings.ai_quota_backend == "postgres"
    limiter = (
        RateLimitCapability(admission_in_fallback=quota_aware_fallback)
        if settings.ai_rate_limit_enabled
        else None
    )

    if fallback_enabled:
        if limiter is not None and quota_aware_fallback:
            capabilities.append(QuotaAwareModelFallback(fallback_model, limiter))
        else:
            capabilities.append(
                ModelFallback(fallback_model, fallback_on=FALLBACK_ERRORS)
            )

    if limiter is not None:
        # The separate limiter still observes provider errors and successful
        # responses before retry/fallback. Admission is delegated only once.
        capabilities.append(limiter)

    return capabilities


def model_settings() -> dict:
    """Return centralized model settings."""

    return {
        "request_timeout": settings.ai_request_timeout_seconds,
        # Avoid multiplying SDK and application retries.
        "max_retries": 0,
    }


def log_attempts(attempts, operation: str) -> None:
    """Performing structured logging: Log failed model attempts without exposing sensitive content."""

    for attempt in attempts or []:
        raw_error = getattr(attempt, "error", None)
        error_text = str(raw_error or "")

        # Extract only the exception class name.
        error_type = "unknown"

        if isinstance(raw_error, BaseException):
            error_type = type(raw_error).__name__
        else:
            match = re.match(
                r"^([A-Za-z_][A-Za-z0-9_]*):",
                error_text,
            )

            if match:
                error_type = match.group(1)

        # Extract the HTTP status without logging
        # the provider's complete response body.
        status_code = getattr(
            raw_error,
            "status_code",
            None,
        )

        if status_code is None:
            match = re.search(
                r"\bstatus_code\s*[:=]\s*(\d{3})\b",
                error_text,
            )

            if match:
                status_code = int(match.group(1))

        logger.warning(
            "ai_attempt operation=%s model=%s "
            "provider=%s kind=%s outcome=%s "
            "error_type=%s status_code=%s "
            "retry_after=%s duration=%s",
            operation,
            getattr(attempt, "model_name", "unknown"),
            getattr(attempt, "provider_name", "unknown"),
            getattr(attempt, "kind", "unknown"),
            getattr(attempt, "outcome", "unknown"),
            error_type,
            status_code,
            getattr(attempt, "retry_after", None),
            getattr(attempt, "duration", None),
        )


async def run_agent(
    agent: Agent,
    prompt: str,
    operation: str,
    *,
    deps: Any = None,
    request_limit: int | None = None,
) -> Any:
    """Run an agent with execution limits and observability."""

    started = perf_counter()

    logger.info(
        "ai_started operation=%s",
        operation,
    )

    limit = settings.ai_request_limit if request_limit is None else request_limit
    if not 1 <= limit <= settings.ai_request_limit:
        raise ValueError("Invalid agent request budget")
    kwargs = {} if deps is None else {"deps": deps}
    try:
        result = await agent.run(
            prompt,
            timeout=settings.ai_run_timeout_seconds,
            usage_limits=UsageLimits(request_limit=limit),
            **kwargs,
        )

        retry_count = 0
        fallback_count = 0
        models_used = set()

        # Inspect all model responses, including tool steps.
        for message in result.all_messages():
            if not isinstance(message, ModelResponse):
                continue

            if message.model_name:
                models_used.add(message.model_name)

            attempts = message.failed_attempts or []

            log_attempts(attempts, operation)

            for attempt in attempts:
                kind = getattr(attempt, "kind", None)

                if kind == "retry":
                    retry_count += 1

                elif kind == "fallback":
                    fallback_count += 1

        # Do not treat a safety refusal as a normal answer.
        if result.response.finish_reason == "content_filter":
            raise AIServiceUnavailable(f"Model safety refusal during {operation}")

        logger.info(
            "ai_success operation=%s final_model=%s "
            "models_used=%s retries=%d fallbacks=%d "
            "latency_seconds=%.2f",
            operation,
            result.response.model_name,
            sorted(models_used),
            retry_count,
            fallback_count,
            perf_counter() - started,
        )

        return result.output

    except QuotaDeferred as error:
        if error.reason == "request-too-large":
            logger.warning(
                "ai_input_too_large operation=%s",
                operation,
            )

            raise AIServiceUnavailable(
                f"{operation}: input exceeds token budget"
            ) from error

        # Temporary quota problems must reach
        # the email pipeline for scheduling.

        raise

    except (
        ModelAPIError,
        FallbackExceptionGroup,
        ModelRequestTimeout,
        RunTimedOut,
        UsageLimitExceeded,
        UnexpectedModelBehavior,
        ContentFilterError,
    ) as error:
        log_attempts(
            getattr(error, "attempts", []),
            operation,
        )

        if isinstance(error, FallbackExceptionGroup):
            deferred = quota_deferral_from_group(error)
            if deferred is not None:
                logger.warning(
                    "ai_quota_chain_deferred operation=%s retry_after=%s",
                    operation,
                    deferred.retry_after,
                )
                raise deferred from error

        # Log error category without exposing email content
        # or complete provider request/response bodies.
        logger.error(
            "ai_failure operation=%s error_type=%s status_code=%s latency_seconds=%.2f",
            operation,
            type(error).__name__,
            getattr(error, "status_code", None),
            perf_counter() - started,
        )

        if isinstance(error, UnexpectedModelBehavior):
            raise ModelOutputUnavailable(
                f"{operation}: {type(error).__name__}"
            ) from error
        raise AIServiceUnavailable(f"{operation}: {type(error).__name__}") from error
