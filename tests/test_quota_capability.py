
from collections import Counter
from unittest.mock import AsyncMock, Mock

import pytest

from pydantic_ai import Agent

from pydantic_ai.capabilities import (
    ModelFallback,
    RetryOnModelErrors,
)

from pydantic_ai.exceptions import (
    ModelRateLimitError,
    ModelOverloadedError,
)

from pydantic_ai.messages import (
    ModelResponse,
    TextPart,
)

from pydantic_ai.models.function import FunctionModel

from app.config import settings

from app.ai.rate_limiter import (
    RateLimitCapability,
)

from app.ai.quota_controller import (
    QuotaDeferred,
)

from app.ai.quota_store import (
    QuotaStorageUnavailable,
)


pytestmark = pytest.mark.asyncio


def success_response():

    return ModelResponse(
        parts=[TextPart("SUCCESS")]
    )


@pytest.fixture(autouse=True)
def postgres_backend(monkeypatch):

    monkeypatch.setattr(
        settings,
        "ai_quota_backend",
        "postgres",
    )


def make_agent(
    callback,
    controller,
    estimator,
    model_name="primary",
):

    model = FunctionModel(
        callback,
        model_name=model_name,
    )

    agent = Agent(
        model,
        capabilities=[
            RateLimitCapability(
                quota_controller=controller,
                token_estimator=estimator,
            ),
        ],
    )

    return agent, model


async def test_postgres_backend_reserves_tokens():

    controller = AsyncMock()
    estimator = Mock(return_value=1200)

    async def primary(messages, info):

        return success_response()

    agent, model = make_agent(
        primary,
        controller,
        estimator,
    )

    result = await agent.run("Test")

    assert result.output == "SUCCESS"

    # Quota must be reserved exactly once.
    controller.acquire.assert_awaited_once_with(
    model.model_id,
    1200,
)

    # Token estimation must occur before admission.
    # Successful responses may also trigger telemetry.
    assert estimator.call_count >= 1


async def test_quota_denial_prevents_model_call():

    controller = AsyncMock()

    controller.acquire.side_effect = (
        QuotaDeferred(
            "primary",
            "daily-quota",
            3600,
        )
    )

    estimator = Mock(return_value=1200)

    calls = []

    async def primary(messages, info):

        calls.append("primary")

        return success_response()

    agent, _ = make_agent(
        primary,
        controller,
        estimator,
    )

    with pytest.raises(QuotaDeferred):

        await agent.run("Test")

    assert calls == []


async def test_database_failure_prevents_model_call():

    controller = AsyncMock()

    controller.acquire.side_effect = (
        QuotaStorageUnavailable(
            "Database unavailable"
        )
    )

    estimator = Mock(return_value=100)

    calls = []

    async def primary(messages, info):

        calls.append("primary")

        return success_response()

    agent, _ = make_agent(
        primary,
        controller,
        estimator,
    )

    with pytest.raises(
        QuotaStorageUnavailable
    ):

        await agent.run("Test")

    assert calls == []


async def test_every_retry_and_fallback_reserves_quota():

    controller = AsyncMock()

    estimator = Mock(return_value=100)

    calls = Counter()

    async def primary(messages, info):

        calls["primary"] += 1

        raise ModelOverloadedError(
            "primary",
            "Simulated overload",
            retry_after=0.001,
        )

    async def fallback(messages, info):

        calls["fallback"] += 1

        return success_response()

    primary_model = FunctionModel(
        primary,
        model_name="primary",
    )

    fallback_model = FunctionModel(
        fallback,
        model_name="fallback",
    )

    agent = Agent(
        primary_model,
        capabilities=[
            RetryOnModelErrors(
                max_attempts=2,
                initial_delay=0.001,
                max_delay=0.01,
            ),
            ModelFallback(fallback_model),
            RateLimitCapability(
                quota_controller=controller,
                token_estimator=estimator,
            ),
        ],
    )

    result = await agent.run("Test")

    assert result.output == "SUCCESS"

    assert calls == Counter({
        "primary": 2,
        "fallback": 1,
    })

    admissions = [
        call.args
        for call in controller.acquire.await_args_list
    ]

    assert admissions == [
        (primary_model.model_id, 100),
        (primary_model.model_id, 100),
        (fallback_model.model_id, 100),
    ]

    # Two primary attempts and one fallback attempt
    # must each reserve quota exactly once.
    assert controller.acquire.await_count == 3

    # Additional estimation is permitted for
    # post-response token usage measurement.
    assert estimator.call_count >= 3

async def test_memory_backend_does_not_use_postgres(
    monkeypatch,
):

    import app.ai.rate_limiter as module

    monkeypatch.setattr(
        settings,
        "ai_quota_backend",
        "memory",
    )

    memory_limiter = AsyncMock()

    monkeypatch.setattr(
        module,
        "shared_rate_limiter",
        memory_limiter,
    )

    controller = AsyncMock()

    estimator = Mock(return_value=100)

    async def primary(messages, info):

        return success_response()

    agent, model = make_agent(
        primary,
        controller,
        estimator,
    )

    result = await agent.run("Test")

    assert result.output == "SUCCESS"

    memory_limiter.acquire.assert_awaited_once_with(
        model.model_id
    )

    controller.acquire.assert_not_called()

    estimator.assert_not_called()


async def test_provider_cooldown_recorded_before_retry(
    monkeypatch,
):

    from pydantic_ai.exceptions import ModelRateLimitError

    controller = AsyncMock()

    estimator = Mock(return_value=100)

    operations = []

    calls = 0

    async def acquire(*args):

        operations.append("admission")

    async def cooldown(*args):

        operations.append("cooldown")

    controller.acquire.side_effect = acquire

    controller.store.set_cooldown.side_effect = cooldown

    async def primary(messages, info):

        nonlocal calls

        calls += 1

        operations.append("model")

        if calls == 1:

            raise ModelRateLimitError(
                "primary",
                "Simulated rate limit",
                retry_after=0.001,
            )

        return success_response()

    model = FunctionModel(
        primary,
        model_name="primary",
    )

    agent = Agent(
        model,
        capabilities=[
            RetryOnModelErrors(
                max_attempts=2,
                initial_delay=0.001,
                max_delay=0.01,
            ),
            RateLimitCapability(
                quota_controller=controller,
                token_estimator=estimator,
            ),
        ],
    )

    result = await agent.run("Test")

    assert result.output == "SUCCESS"

    assert operations == [
        "admission",
        "model",
        "cooldown",
        "admission",
        "model",
    ]

    controller.store.set_cooldown.assert_awaited_once_with(
        model.model_id,
        0.001,
    )


async def test_token_measurement_with_reported_usage(
    caplog,
):

    import logging
    from types import SimpleNamespace

    controller = AsyncMock()

    estimator = Mock(return_value=1200)

    capability = RateLimitCapability(
        quota_controller=controller,
        token_estimator=estimator,
    )

    request_context = SimpleNamespace(
        model=SimpleNamespace(
            model_id="primary",
        ),
    )

    response = SimpleNamespace(
        usage=SimpleNamespace(
            input_tokens=800,
        ),
    )

    with caplog.at_level(logging.INFO):

        result = await capability.after_model_request(
            None,
            request_context=request_context,
            response=response,
        )

    assert result is response

    estimator.assert_called_once_with(
        request_context
    )

    assert "estimated_input_tokens=1200" in caplog.text

    assert "actual_input_tokens=800" in caplog.text

    assert "reservation_ratio=1.500" in caplog.text

    # Measurement must not reserve quota again.
    controller.acquire.assert_not_awaited()


@pytest.mark.parametrize(
    "actual_tokens",
    [None, 0, -1],
)
async def test_token_measurement_skips_missing_usage(
    actual_tokens,
):

    from types import SimpleNamespace

    controller = AsyncMock()

    estimator = Mock(return_value=100)

    capability = RateLimitCapability(
        quota_controller=controller,
        token_estimator=estimator,
    )

    response = SimpleNamespace(
        usage=SimpleNamespace(
            input_tokens=actual_tokens,
        ),
    )

    result = await capability.after_model_request(
        None,
        request_context=Mock(),
        response=response,
    )

    assert result is response

    estimator.assert_not_called()

    controller.acquire.assert_not_awaited()


async def test_token_underestimation_is_logged(
    caplog,
):

    import logging
    from types import SimpleNamespace

    capability = RateLimitCapability(
        quota_controller=AsyncMock(),
        token_estimator=Mock(return_value=100),
    )

    request_context = SimpleNamespace(
        model=SimpleNamespace(
            model_id="primary",
        ),
    )

    response = SimpleNamespace(
        usage=SimpleNamespace(
            input_tokens=200,
        ),
    )

    with caplog.at_level(logging.WARNING):

        result = await capability.after_model_request(
            None,
            request_context=request_context,
            response=response,
        )

    assert result is response

    assert "ai_token_underestimated" in caplog.text


async def test_measurement_failure_preserves_response(
    caplog,
):

    import logging
    from types import SimpleNamespace

    capability = RateLimitCapability(
        quota_controller=AsyncMock(),
        token_estimator=Mock(
            side_effect=ValueError(
                "Simulated telemetry failure"
            )
        ),
    )

    response = SimpleNamespace(
        usage=SimpleNamespace(
            input_tokens=100,
        ),
    )

    with caplog.at_level(logging.WARNING):

        result = await capability.after_model_request(
            None,
            request_context=Mock(),
            response=response,
        )

    assert result is response

    assert (
        "ai_token_measurement_failed"
        in caplog.text
    )
