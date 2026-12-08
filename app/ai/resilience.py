
import logging
from time import perf_counter
from typing import Any
import re

from pydantic_ai import Agent
from app.ai.quota_controller import QuotaDeferred
from app.ai.rate_limiter import RateLimitCapability

from pydantic_ai.capabilities import (
    ModelFallback,
    RetryOnModelErrors,
    TRANSIENT_MODEL_ERRORS,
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

from app.config import settings


logger = logging.getLogger(__name__)


class AIServiceUnavailable(RuntimeError):
    """Raised when AI processing cannot safely complete."""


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
    
def build_capabilities(fallback_model):
    """Build shared production resilience capabilities."""

    capabilities = [
        RetryOnModelErrors(
            retry_on=RETRY_ERRORS,
            max_attempts=settings.ai_max_attempts,
            initial_delay=(
                settings.ai_initial_delay_seconds
            ),
            max_delay=(
                settings.ai_max_delay_seconds
            ),
        )
    ]

    if settings.ai_fallback_enabled and fallback_model:

        capabilities.append(
            ModelFallback(
                fallback_model,
                fallback_on=FALLBACK_ERRORS,
            )
        )

    if settings.ai_rate_limit_enabled:

        capabilities.append(
            RateLimitCapability()
        )

    return capabilities

def model_settings() -> dict:
    """Return centralized model settings."""

    return {
        "request_timeout": settings.ai_request_timeout_seconds,

        # Avoid multiplying SDK and application retries.
        "max_retries": 0,
    }



def log_attempts(attempts, operation: str) -> None:
    """Performing structured logging: Log failed model attempts without exposing sensitive content. """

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
) -> Any:
    """Run an agent with execution limits and observability."""

    started = perf_counter()

    logger.info(
        "ai_started operation=%s",
        operation,
    )

    try:

        result = await agent.run(
    prompt,
    timeout=settings.ai_run_timeout_seconds,
    usage_limits=UsageLimits(
        request_limit=settings.ai_request_limit,
    ),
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

            raise AIServiceUnavailable(
                f"Model safety refusal during {operation}"
            )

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

        # Log error category without exposing email content
        # or complete provider request/response bodies.
        logger.error(
            "ai_failure operation=%s "
            "error_type=%s status_code=%s "
            "latency_seconds=%.2f",
            operation,
            type(error).__name__,
            getattr(error, "status_code", None),
            perf_counter() - started,
        )

        raise AIServiceUnavailable(
            f"{operation}: {type(error).__name__}"
        ) from error
