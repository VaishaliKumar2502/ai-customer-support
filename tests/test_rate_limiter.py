
import asyncio

from collections import Counter
from time import monotonic
from unittest.mock import AsyncMock

import pytest

from pydantic_ai import Agent
from pydantic_ai.capabilities import (
    ModelFallback,
    RetryOnModelErrors,
)
from pydantic_ai.exceptions import (
    ModelOverloadedError,
)
from pydantic_ai.messages import (
    ModelResponse,
    TextPart,
)
from pydantic_ai.models.function import FunctionModel

from app.ai.rate_limiter import (
    RateLimitCapability,
    SlidingWindowRateLimiter,
)


# --------------------------------------------------
# Configuration validation
# --------------------------------------------------

@pytest.mark.parametrize(
    "max_requests,window",
    [
        (0, 60),
        (-1, 60),
        (2, 0),
        (2, -1),
    ],
)
def test_invalid_limiter_configuration(
    max_requests,
    window,
):

    with pytest.raises(ValueError):

        SlidingWindowRateLimiter(
            max_requests=max_requests,
            window_seconds=window,
        )


# --------------------------------------------------
# Basic rate limiting
# --------------------------------------------------

@pytest.mark.asyncio
async def test_requests_within_limit():

    limiter = SlidingWindowRateLimiter(
        max_requests=3,
        window_seconds=60,
    )

    async def acquire_requests():

        for _ in range(3):
            await limiter.acquire("primary")

    # All three requests should be admitted without
    # waiting for the 60-second window to expire.
    await asyncio.wait_for(
        acquire_requests(),
        timeout=2,
    )


@pytest.mark.asyncio
async def test_excess_request_waits():

    limiter = SlidingWindowRateLimiter(
        max_requests=2,
        window_seconds=0.15,
    )

    started = monotonic()

    await limiter.acquire("primary")
    await limiter.acquire("primary")
    await limiter.acquire("primary")

    elapsed = monotonic() - started

    assert elapsed >= 0.14


@pytest.mark.asyncio
async def test_expired_requests_release_capacity():

    limiter = SlidingWindowRateLimiter(
        max_requests=1,
        window_seconds=0.1,
    )

    await limiter.acquire("primary")

    await asyncio.sleep(0.12)

    await asyncio.wait_for(
        limiter.acquire("primary"),
        timeout=0.08,
    )


# --------------------------------------------------
# Model-specific budgets
# --------------------------------------------------

@pytest.mark.asyncio
async def test_models_have_independent_budgets():

    limiter = SlidingWindowRateLimiter(
        max_requests=1,
        window_seconds=60,
    )

    await limiter.acquire("primary")

    # Primary is full, but fallback has its own budget.
    await asyncio.wait_for(
        limiter.acquire("fallback"),
        timeout=2,
    )


# --------------------------------------------------
# Concurrent admission
# --------------------------------------------------


@pytest.mark.asyncio
async def test_concurrent_requests_respect_window():

    window = 0.15

    limiter = SlidingWindowRateLimiter(
        max_requests=2,
        window_seconds=window,
    )

    async def request():

        # Measure actual admission time rather
        # than time observed after admission.
        return await limiter.acquire("primary")

    timestamps = await asyncio.wait_for(
        asyncio.gather(
            *[request() for _ in range(6)]
        ),
        timeout=5,
    )

    timestamps.sort()

    assert len(timestamps) == 6

    for index in range(
        2,
        len(timestamps),
    ):

        difference = (
            timestamps[index]
            - timestamps[index - 2]
        )

        assert difference >= window - 0.000001, (
            f"Rolling window violated: "
            f"{difference:.6f}s between admissions; "
            f"expected at least {window}s. "
            f"Admissions: {timestamps}"
        )

# --------------------------------------------------
# Cancellation while waiting
# --------------------------------------------------

@pytest.mark.asyncio
async def test_cancelled_waiter_does_not_consume_slot():

    limiter = SlidingWindowRateLimiter(
        max_requests=1,
        window_seconds=0.2,
    )

    await limiter.acquire("primary")

    task = asyncio.create_task(
        limiter.acquire("primary")
    )

    try:

        await asyncio.sleep(0.01)

        assert not task.done()

        task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await task

        await asyncio.sleep(0.21)

        # The cancelled task must not have reserved
        # another slot in the rolling window.
        await asyncio.wait_for(
            limiter.acquire("primary"),
            timeout=0.1,
        )

    finally:

        if not task.done():

            task.cancel()

            await asyncio.gather(
                task,
                return_exceptions=True,
            )


# --------------------------------------------------
# Pydantic AI integration
# --------------------------------------------------

def success_response():

    return ModelResponse(
        parts=[TextPart("SUCCESS")]
    )


@pytest.mark.asyncio
async def test_capability_counts_every_retry_and_fallback():

    calls = Counter()

    limiter = SlidingWindowRateLimiter(
        max_requests=100,
        window_seconds=60,
    )

    limiter.acquire = AsyncMock(
        wraps=limiter.acquire
    )

    async def primary(messages, info):

        calls["primary"] += 1

        raise ModelOverloadedError(
            "primary",
            "Simulated overload",
            retry_after=0.001,
        )

    async def fallback(messages, info):

        calls["fallback"] += 1

        if calls["fallback"] == 1:

            raise ModelOverloadedError(
                "fallback",
                "Simulated fallback overload",
                retry_after=0.001,
            )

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
            RateLimitCapability(limiter),
        ],
    )

    result = await agent.run("Test")

    assert result.output == "SUCCESS"

    assert calls == Counter({
        "primary": 2,
        "fallback": 2,
    })

    admitted_models = [
        call.args[0]
        for call in limiter.acquire.await_args_list
    ]

    assert admitted_models == [
        primary_model.model_id,
        primary_model.model_id,
        fallback_model.model_id,
        fallback_model.model_id,
    ]


@pytest.mark.asyncio
async def test_two_agents_share_one_budget():

    limiter = SlidingWindowRateLimiter(
        max_requests=1,
        window_seconds=0.15,
    )

    timestamps = []

    async def fake_model(messages, info):

        timestamps.append(monotonic())

        return success_response()

    model = FunctionModel(
        fake_model,
        model_name="shared-model",
    )

    classifier = Agent(
        model,
        capabilities=[
            RateLimitCapability(limiter),
        ],
    )

    support_agent = Agent(
        model,
        capabilities=[
            RateLimitCapability(limiter),
        ],
    )

    results = await asyncio.gather(
        classifier.run("Classify this email"),
        support_agent.run("Write this reply"),
    )

    assert all(
        result.output == "SUCCESS"
        for result in results
    )

    assert len(timestamps) == 2

    assert (
        timestamps[1] - timestamps[0]
        >= 0.14
    )


# --------------------------------------------------
# Deterministic clock for rate-limiter testing
# --------------------------------------------------

class FakeClock:

    def __init__(self):

        self.now = 0.0

        self.sleep_calls = []

    def monotonic(self):

        return self.now

    async def sleep(self, seconds):

        self.sleep_calls.append(seconds)

        self.now += seconds

        await asyncio.sleep(0)

    def advance(self, seconds):

        self.now += seconds


# --------------------------------------------------
# Requests inside quota must not wait
# --------------------------------------------------

@pytest.mark.asyncio
async def test_virtual_clock_immediate_admission():

    clock = FakeClock()

    limiter = SlidingWindowRateLimiter(
        max_requests=3,
        window_seconds=60,
        clock=clock.monotonic,
        sleep=clock.sleep,
    )

    timestamps = [
        await limiter.acquire("primary")
        for _ in range(3)
    ]

    assert timestamps == [
        0.0,
        0.0,
        0.0,
    ]

    assert clock.sleep_calls == []


# --------------------------------------------------
# Quota exhaustion waits exactly until expiry
# --------------------------------------------------

@pytest.mark.asyncio
async def test_virtual_clock_exact_wait():

    clock = FakeClock()

    limiter = SlidingWindowRateLimiter(
        max_requests=2,
        window_seconds=60,
        clock=clock.monotonic,
        sleep=clock.sleep,
    )

    await limiter.acquire("primary")

    await limiter.acquire("primary")

    clock.advance(15)

    admitted_at = await limiter.acquire(
        "primary"
    )

    assert admitted_at == 60.0

    assert clock.sleep_calls == [45.0]


# --------------------------------------------------
# Exact rolling-window boundary
# --------------------------------------------------

@pytest.mark.asyncio
async def test_virtual_clock_window_boundary():

    clock = FakeClock()

    limiter = SlidingWindowRateLimiter(
        max_requests=1,
        window_seconds=60,
        clock=clock.monotonic,
        sleep=clock.sleep,
    )

    first = await limiter.acquire("primary")

    clock.advance(60)

    second = await limiter.acquire("primary")

    assert first == 0.0

    assert second == 60.0

    assert clock.sleep_calls == []


# --------------------------------------------------
# Model budgets remain independent
# --------------------------------------------------

@pytest.mark.asyncio
async def test_virtual_clock_model_isolation():

    clock = FakeClock()

    limiter = SlidingWindowRateLimiter(
        max_requests=1,
        window_seconds=60,
        clock=clock.monotonic,
        sleep=clock.sleep,
    )

    primary = await limiter.acquire(
        "primary"
    )

    fallback = await limiter.acquire(
        "fallback"
    )

    assert primary == 0.0

    assert fallback == 0.0

    assert clock.sleep_calls == []


# --------------------------------------------------
# Staggered request timestamps
# --------------------------------------------------

@pytest.mark.asyncio
async def test_virtual_clock_staggered_requests():

    clock = FakeClock()

    limiter = SlidingWindowRateLimiter(
        max_requests=2,
        window_seconds=60,
        clock=clock.monotonic,
        sleep=clock.sleep,
    )

    first = await limiter.acquire("primary")

    clock.advance(20)

    second = await limiter.acquire("primary")

    clock.advance(10)

    third = await limiter.acquire("primary")

    fourth = await limiter.acquire("primary")

    assert [
        first,
        second,
        third,
        fourth,
    ] == [
        0.0,
        20.0,
        60.0,
        80.0,
    ]

    assert clock.sleep_calls == [
        30.0,
        20.0,
    ]

