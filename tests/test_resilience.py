
import pytest

import asyncio

from time import perf_counter

from pydantic_ai.exceptions import UsageLimitExceeded
from pydantic_ai.messages import ToolCallPart

from collections import Counter
from pydantic_ai.messages import UserPromptPart

from pydantic_ai import models
from pydantic_ai.exceptions import RunTimedOut

from unittest.mock import AsyncMock

from pydantic_ai import Agent
from pydantic_ai.exceptions import (
    ModelOverloadedError,
    ModelRateLimitError,
    ModelQuotaExceededError,
    ModelHTTPError,
)
from pydantic_ai.messages import (
    ModelResponse,
    TextPart,
)
from pydantic_ai.models.function import FunctionModel

from app.config import settings
from app.ai.schemas import Classification
from app.ai.resilience import (
    AIServiceUnavailable,
    build_capabilities,
    run_agent,
)

import app.ai.decide as decision_module


# All tests in this file use asyncio.
pytestmark = pytest.mark.asyncio


# --------------------------------------------------
# Test configuration
# --------------------------------------------------

@pytest.fixture(autouse=True)
def test_settings(monkeypatch):
    """Use deterministic, fast test settings."""

    monkeypatch.setattr(
        settings, "ai_max_attempts", 2
    )

    monkeypatch.setattr(
        settings,
        "ai_rate_limit_enabled",
        False,
    )

    monkeypatch.setattr(
        settings, "ai_initial_delay_seconds", 0.001
    )

    monkeypatch.setattr(
        settings, "ai_max_delay_seconds", 0.01
    )

    monkeypatch.setattr(
        settings, "ai_fallback_enabled", True
    )

    monkeypatch.setattr(
        settings, "ai_run_timeout_seconds", 10.0
    )

    monkeypatch.setattr(
        settings, "ai_request_limit", 10
    )

@pytest.fixture(autouse=True)
def prevent_live_model_requests(monkeypatch):
    """Prevent accidental requests to real AI providers."""

    monkeypatch.setattr(
        models,
        "ALLOW_MODEL_REQUESTS",
        False,
    )

# --------------------------------------------------
# Test helpers
# --------------------------------------------------

def success_response():
    return ModelResponse(
        parts=[TextPart("SUCCESS")]
    )


def overloaded_error(model):
    return ModelOverloadedError(
        model,
        "Simulated HTTP 503",
        retry_after=0.001,
    )


def rate_limit_error(model):
    return ModelRateLimitError(
        model,
        "Simulated HTTP 429",
        retry_after=0.001,
    )


def quota_error(model):
    return ModelQuotaExceededError(
        model,
        "Simulated exhausted daily quota",
    )


def create_test_agent(primary, fallback):
    """Create a fake agent using production resilience."""

    primary_model = FunctionModel(
        primary,
        model_name="primary",
    )

    fallback_model = FunctionModel(
        fallback,
        model_name="fallback",
    )

    return Agent(
        primary_model,
        capabilities=build_capabilities(
            fallback_model
        ),
        model_settings={
            "request_timeout": 5.0,
            "max_retries": 0,
        },
    )


def create_fake_model(name, outcomes, calls):
    """Return predetermined responses or errors."""

    outcomes = iter(outcomes)

    def model(messages, info):

        calls.append(name)

        outcome = next(outcomes)

        if isinstance(outcome, Exception):
            raise outcome

        return success_response()

    return model


# --------------------------------------------------
# Tests 1-9: Success, retry, fallback and quota
# --------------------------------------------------

@pytest.mark.parametrize(
    "primary_outcomes,fallback_outcomes,"
    "expected_calls,should_fail",
    [
        pytest.param(
            ["success"],
            [],
            ["primary"],
            False,
            id="primary-success",
        ),

        pytest.param(
            [
                overloaded_error("primary"),
                "success",
            ],
            [],
            ["primary", "primary"],
            False,
            id="503-recovers-after-retry",
        ),

        pytest.param(
            [
                overloaded_error("primary"),
                overloaded_error("primary"),
            ],
            ["success"],
            [
                "primary",
                "primary",
                "fallback",
            ],
            False,
            id="503-activates-fallback",
        ),

        pytest.param(
            [
                overloaded_error("primary"),
                overloaded_error("primary"),
            ],
            [
                overloaded_error("fallback"),
                "success",
            ],
            [
                "primary",
                "primary",
                "fallback",
                "fallback",
            ],
            False,
            id="fallback-recovers-after-retry",
        ),

        pytest.param(
            [
                overloaded_error("primary"),
                overloaded_error("primary"),
            ],
            [
                overloaded_error("fallback"),
                overloaded_error("fallback"),
            ],
            [
                "primary",
                "primary",
                "fallback",
                "fallback",
            ],
            True,
            id="both-models-unavailable",
        ),

        pytest.param(
            [
                rate_limit_error("primary"),
                "success",
            ],
            [],
            ["primary", "primary"],
            False,
            id="429-recovers-after-retry",
        ),

        pytest.param(
            [
                rate_limit_error("primary"),
                rate_limit_error("primary"),
            ],
            ["success"],
            [
                "primary",
                "primary",
                "fallback",
            ],
            False,
            id="429-activates-fallback",
        ),

        pytest.param(
            [quota_error("primary")],
            ["success"],
            ["primary", "fallback"],
            False,
            id="quota-exhausted-skips-retry",
        ),

        pytest.param(
            [quota_error("primary")],
            [quota_error("fallback")],
            ["primary", "fallback"],
            True,
            id="both-models-quota-exhausted",
        ),
    ],
)
async def test_model_resilience(
    primary_outcomes,
    fallback_outcomes,
    expected_calls,
    should_fail,
):

    calls = []

    primary = create_fake_model(
        "primary",
        primary_outcomes,
        calls,
    )

    fallback = create_fake_model(
        "fallback",
        fallback_outcomes,
        calls,
    )

    agent = create_test_agent(
        primary,
        fallback,
    )

    if should_fail:

        with pytest.raises(AIServiceUnavailable):

            await run_agent(
                agent, "Test", "test"
            )

    else:

        result = await run_agent(
            agent, "Test", "test"
        )

        assert result == "SUCCESS"

    assert calls == expected_calls


# --------------------------------------------------
# Test 10: Fallback disabled
# --------------------------------------------------

async def test_fallback_disabled(monkeypatch):

    monkeypatch.setattr(
        settings,
        "ai_fallback_enabled",
        False,
    )

    calls = []

    primary = create_fake_model(
        "primary",
        [
            overloaded_error("primary"),
            overloaded_error("primary"),
        ],
        calls,
    )

    fallback = create_fake_model(
        "fallback",
        ["success"],
        calls,
    )

    agent = create_test_agent(
        primary,
        fallback,
    )

    with pytest.raises(AIServiceUnavailable):

        await run_agent(
            agent, "Test", "test"
        )

    assert calls == [
        "primary",
        "primary",
    ]


# --------------------------------------------------
# Tests 11-12: Permanent API failures
# --------------------------------------------------

@pytest.mark.parametrize(
    "status_code",
    [
        pytest.param(
            401,
            id="invalid-credentials",
        ),
        pytest.param(
            400,
            id="invalid-request",
        ),
    ],
)
async def test_permanent_error_no_retry(
    status_code,
):

    calls = []

    primary = create_fake_model(
        "primary",
        [
            ModelHTTPError(
                status_code=status_code,
                model_name="primary",
                body={
                    "error": "Simulated permanent error"
                },
            )
        ],
        calls,
    )

    fallback = create_fake_model(
        "fallback",
        ["success"],
        calls,
    )

    agent = create_test_agent(
        primary,
        fallback,
    )

    with pytest.raises(AIServiceUnavailable):

        await run_agent(
            agent, "Test", "test"
        )

    assert calls == ["primary"]


# --------------------------------------------------
# Test 13: Programming errors remain visible
# --------------------------------------------------

async def test_programming_error_not_swallowed():

    calls = []

    primary = create_fake_model(
        "primary",
        [
            ValueError(
                "Simulated programming error"
            )
        ],
        calls,
    )

    fallback = create_fake_model(
        "fallback",
        ["success"],
        calls,
    )

    agent = create_test_agent(
        primary,
        fallback,
    )

    with pytest.raises(
        ValueError,
        match="Simulated programming error",
    ):

        await run_agent(
            agent, "Test", "test"
        )

    assert calls == ["primary"]


# --------------------------------------------------
# Test 14: Classification unavailable
# --------------------------------------------------

async def test_classifier_failure_escalates(
    monkeypatch,
):

    classifier_mock = AsyncMock(
        side_effect=AIServiceUnavailable(
            "Simulated classifier outage"
        )
    )

    support_mock = AsyncMock()

    monkeypatch.setattr(
        decision_module,
        "classify",
        classifier_mock,
    )

    monkeypatch.setattr(
        decision_module,
        "write_reply",
        support_mock,
    )

    decision = await decision_module.decide(
        "My shelf is damaged."
    )

    assert decision.action == "escalate"
    assert decision.section == "other"
    assert decision.proposed_action is None
    assert "Technical AI failure" in decision.reason
    assert "colleague" in decision.reply

    classifier_mock.assert_awaited_once_with(
        "My shelf is damaged."
    )

    support_mock.assert_not_called()


# --------------------------------------------------
# Test 15: Support agent unavailable
# --------------------------------------------------

async def test_support_agent_failure_preserves_category(
    monkeypatch,
):

    classification = Classification(
        section="shelving",
        language="English",
        needs_human=False,
        reason="Customer reports damaged panel.",
        acknowledgement=(
            "Thank you for your message. "
            "A colleague will review it."
        ),
    )

    classifier_mock = AsyncMock(
        return_value=classification
    )

    support_mock = AsyncMock(
        side_effect=AIServiceUnavailable(
            "Simulated support agent outage"
        )
    )

    monkeypatch.setattr(
        decision_module,
        "classify",
        classifier_mock,
    )

    monkeypatch.setattr(
        decision_module,
        "write_reply",
        support_mock,
    )

    question = "Panel 4 of my HP-S3 is cracked."

    decision = await decision_module.decide(
        question
    )

    assert decision.action == "escalate"
    assert decision.section == "shelving"
    assert decision.proposed_action is None
    assert "Technical AI failure" in decision.reason

    assert (
        decision.reply
        == classification.acknowledgement
    )

    classifier_mock.assert_awaited_once_with(
        question
    )

    support_mock.assert_awaited_once_with(
        question,
        "shelving",
    )


# --------------------------------------------------
# Test 16: Mandatory business escalation
# --------------------------------------------------

async def test_business_escalation_preserved(
    monkeypatch,
):

    classification = Classification(
        section="returns-and-warranty",
        language="English",
        needs_human=True,
        reason="Customer requests a refund.",
        acknowledgement=(
            "A colleague will review your request."
        ),
    )

    classifier_mock = AsyncMock(
        return_value=classification
    )

    support_mock = AsyncMock()

    monkeypatch.setattr(
        decision_module,
        "classify",
        classifier_mock,
    )

    monkeypatch.setattr(
        decision_module,
        "write_reply",
        support_mock,
    )

    decision = await decision_module.decide(
        "I want a refund."
    )

    assert decision.action == "escalate"

    assert (
        decision.section
        == "returns-and-warranty"
    )

    assert decision.proposed_action is None

    assert (
        decision.reason
        == classification.reason
    )

    assert (
        decision.reply
        == classification.acknowledgement
    )

    classifier_mock.assert_awaited_once()

    support_mock.assert_not_called()


# --------------------------------------------------
# Test 17: Attachment escalation
# --------------------------------------------------

async def test_attachment_escalation_preserved(
    monkeypatch,
):

    classification = Classification(
        section="shelving",
        language="English",
        needs_human=False,
        reason="Damaged panel.",
        acknowledgement=(
            "A colleague will review your message."
        ),
    )

    classifier_mock = AsyncMock(
        return_value=classification
    )

    support_mock = AsyncMock()

    monkeypatch.setattr(
        decision_module,
        "classify",
        classifier_mock,
    )

    monkeypatch.setattr(
        decision_module,
        "write_reply",
        support_mock,
    )

    decision = await decision_module.decide(
        "Please see attached image.",
        has_attachments=True,
    )

    assert decision.action == "escalate"
    assert decision.section == "shelving"

    assert (
        decision.reason
        == "The email has attachments"
    )

    assert decision.proposed_action is None

    assert (
        decision.reply
        == classification.acknowledgement
    )

    classifier_mock.assert_awaited_once()

    support_mock.assert_not_called()



# --------------------------------------------------
# Timeout test helper
# --------------------------------------------------

def create_timeout_test_agent(
    primary,
    fallback,
    request_timeout=0.2,
):
    """Create an agent with short test-only deadlines."""

    return Agent(
        FunctionModel(
            primary,
            model_name="primary",
        ),
        capabilities=build_capabilities(
            FunctionModel(
                fallback,
                model_name="fallback",
            )
        ),
        model_settings={
            "request_timeout": request_timeout,
            "max_retries": 0,
        },
    )


# --------------------------------------------------
# TEST 18: Primary request timeout activates fallback
# --------------------------------------------------

async def test_primary_timeout_activates_fallback():

    calls = []

    async def primary(messages, info):
        calls.append("primary")

        # Simulate an unresponsive AI model.
        await asyncio.sleep(10)

        return success_response()

    async def fallback(messages, info):
        calls.append("fallback")

        return success_response()

    agent = create_timeout_test_agent(
        primary,
        fallback,
    )

    result = await run_agent(
        agent,
        "Test request timeout",
        "test",
    )

    assert result == "SUCCESS"

    assert calls == [
        "primary",
        "fallback",
    ]


# --------------------------------------------------
# TEST 19: Both models time out
# --------------------------------------------------

async def test_both_models_timeout():

    calls = []

    async def primary(messages, info):
        calls.append("primary")

        await asyncio.sleep(10)

        return success_response()

    async def fallback(messages, info):
        calls.append("fallback")

        await asyncio.sleep(10)

        return success_response()

    agent = create_timeout_test_agent(
        primary,
        fallback,
    )

    with pytest.raises(AIServiceUnavailable):

        await run_agent(
            agent,
            "Test both models timing out",
            "test",
        )

    assert calls == [
        "primary",
        "fallback",
    ]


# --------------------------------------------------
# TEST 20: Overall run deadline prevents fallback
# --------------------------------------------------

async def test_overall_run_timeout(monkeypatch):

    monkeypatch.setattr(
        settings,
        "ai_run_timeout_seconds",
        0.2,
    )

    calls = []

    async def primary(messages, info):
        calls.append("primary")

        await asyncio.sleep(10)

        return success_response()

    async def fallback(messages, info):
        calls.append("fallback")

        return success_response()

    agent = create_timeout_test_agent(
        primary,
        fallback,
        request_timeout=5.0,
    )

    with pytest.raises(AIServiceUnavailable) as error:

        await run_agent(
            agent,
            "Test overall run timeout",
            "test",
        )

    assert isinstance(
        error.value.__cause__,
        RunTimedOut,
    )

    assert calls == ["primary"]


# --------------------------------------------------
# TEST 21: Slow but healthy model succeeds
# --------------------------------------------------

async def test_slow_healthy_model_succeeds():

    calls = []

    async def primary(messages, info):
        calls.append("primary")

        await asyncio.sleep(0.05)

        return success_response()

    async def fallback(messages, info):
        calls.append("fallback")

        return success_response()

    agent = create_timeout_test_agent(
        primary,
        fallback,
        request_timeout=2.0,
    )

    result = await run_agent(
        agent,
        "Test slow but healthy model",
        "test",
    )

    assert result == "SUCCESS"

    assert calls == ["primary"]


# --------------------------------------------------
# TEST 22: External cancellation propagates correctly
# --------------------------------------------------

async def test_external_cancellation_propagates():

    calls = []

    started = asyncio.Event()
    cleaned_up = asyncio.Event()

    async def primary(messages, info):
        calls.append("primary")

        started.set()

        try:
            await asyncio.sleep(10)

            return success_response()

        finally:
            cleaned_up.set()

    async def fallback(messages, info):
        calls.append("fallback")

        return success_response()

    agent = create_timeout_test_agent(
        primary,
        fallback,
        request_timeout=5.0,
    )

    task = asyncio.create_task(
        run_agent(
            agent,
            "Test cancellation",
            "test",
        )
    )

    try:
        # Wait until the fake model has actually started.
        await asyncio.wait_for(
            started.wait(),
            timeout=3.0,
        )

        # Simulate application shutdown or cancellation.
        task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await task

        assert task.cancelled()
        assert cleaned_up.is_set()

        # Cancellation must not trigger fallback.
        assert calls == ["primary"]

    finally:
        # Prevent orphan tasks if an assertion fails.
        if not task.done():
            task.cancel()

            await asyncio.gather(
                task,
                return_exceptions=True,
            )


# --------------------------------------------------
# Concurrent execution helpers
# --------------------------------------------------

def extract_test_prompt(messages) -> str:
    """Extract the latest user prompt from a fake request."""

    for message in reversed(messages):
        for part in reversed(message.parts):
            if isinstance(part, UserPromptPart):
                assert isinstance(part.content, str)
                return part.content

    raise AssertionError("No user prompt found")


def text_response(text: str) -> ModelResponse:
    return ModelResponse(
        parts=[TextPart(text)]
    )


async def unexpected_fallback(messages, info):
    pytest.fail("Unexpected fallback request")


# --------------------------------------------------
# TEST 23: Four requests execute concurrently
# using one shared agent and one event loop
# --------------------------------------------------

async def test_four_concurrent_requests():

    active = 0
    peak_active = 0
    event_loops = set()

    all_started = asyncio.Event()

    async def primary(messages, info):

        nonlocal active, peak_active

        event_loops.add(
            asyncio.get_running_loop()
        )

        active += 1
        peak_active = max(peak_active, active)

        if active == 4:
            all_started.set()

        try:

            # All four requests must reach this point.
            await asyncio.wait_for(
                all_started.wait(),
                timeout=2.0,
            )

            return success_response()

        finally:
            active -= 1

    agent = create_timeout_test_agent(
        primary,
        unexpected_fallback,
        request_timeout=5.0,
    )

    results = await asyncio.gather(
        *[
            run_agent(
                agent,
                f"Email {i}",
                "test",
            )
            for i in range(4)
        ]
    )

    assert results == ["SUCCESS"] * 4

    assert peak_active == 4

    assert active == 0

    assert len(event_loops) == 1


# --------------------------------------------------
# TEST 24: Concurrent responses remain isolated
# --------------------------------------------------

async def test_concurrent_response_isolation():

    async def primary(messages, info):

        prompt = extract_test_prompt(messages)

        # Different requests complete at different times.
        delays = {
            "Email A": 0.08,
            "Email B": 0.02,
            "Email C": 0.05,
            "Email D": 0.01,
        }

        await asyncio.sleep(delays[prompt])

        return text_response(
            f"Reply for {prompt}"
        )

    agent = create_timeout_test_agent(
        primary,
        unexpected_fallback,
        request_timeout=5.0,
    )

    emails = [
        "Email A",
        "Email B",
        "Email C",
        "Email D",
    ]

    results = await asyncio.gather(
        *[
            run_agent(
                agent,
                email,
                "test",
            )
            for email in emails
        ]
    )

    assert results == [
        "Reply for Email A",
        "Reply for Email B",
        "Reply for Email C",
        "Reply for Email D",
    ]


# --------------------------------------------------
# TEST 25: One failed request does not affect others
# --------------------------------------------------

async def test_concurrent_failure_isolation():

    async def primary(messages, info):

        prompt = extract_test_prompt(messages)

        await asyncio.sleep(0.02)

        if prompt == "Failing email":
            raise quota_error("primary")

        return text_response(
            f"Reply for {prompt}"
        )

    async def fallback(messages, info):

        prompt = extract_test_prompt(messages)

        assert prompt == "Failing email"

        raise quota_error("fallback")

    agent = create_timeout_test_agent(
        primary,
        fallback,
        request_timeout=5.0,
    )

    results = await asyncio.gather(

        run_agent(
            agent,
            "Healthy email A",
            "test",
        ),

        run_agent(
            agent,
            "Failing email",
            "test",
        ),

        run_agent(
            agent,
            "Healthy email B",
            "test",
        ),

        return_exceptions=True,
    )

    assert results[0] == "Reply for Healthy email A"

    assert isinstance(
        results[1],
        AIServiceUnavailable,
    )

    assert results[2] == "Reply for Healthy email B"


# --------------------------------------------------
# TEST 26: Concurrent retries and fallback
# remain independent for each request
# --------------------------------------------------

async def test_concurrent_fallback_isolation():

    primary_calls = Counter()
    fallback_calls = Counter()

    async def primary(messages, info):

        prompt = extract_test_prompt(messages)

        primary_calls[prompt] += 1

        await asyncio.sleep(0.01)

        raise overloaded_error("primary")

    async def fallback(messages, info):

        prompt = extract_test_prompt(messages)

        fallback_calls[prompt] += 1

        await asyncio.sleep(0.01)

        return text_response(
            f"Recovered {prompt}"
        )

    agent = create_timeout_test_agent(
        primary,
        fallback,
        request_timeout=5.0,
    )

    emails = [
        "Email A",
        "Email B",
        "Email C",
        "Email D",
    ]

    results = await asyncio.gather(
        *[
            run_agent(
                agent,
                email,
                "test",
            )
            for email in emails
        ]
    )

    assert results == [
        f"Recovered {email}"
        for email in emails
    ]

    # Original attempt + one retry per email.
    assert primary_calls == Counter({
        email: 2
        for email in emails
    })

    # One successful fallback per email.
    assert fallback_calls == Counter({
        email: 1
        for email in emails
    })


# --------------------------------------------------
# TEST 27: Semaphore limits concurrent execution
# --------------------------------------------------

async def test_concurrency_limit():

    semaphore = asyncio.Semaphore(2)

    active = 0
    peak_active = 0

    two_started = asyncio.Event()

    async def primary(messages, info):

        nonlocal active, peak_active

        active += 1
        peak_active = max(peak_active, active)

        if active == 2:
            two_started.set()

        try:

            await asyncio.wait_for(
                two_started.wait(),
                timeout=2.0,
            )

            await asyncio.sleep(0.02)

            return success_response()

        finally:
            active -= 1

    agent = create_timeout_test_agent(
        primary,
        unexpected_fallback,
        request_timeout=5.0,
    )

    async def limited_request(prompt):

        async with semaphore:

            return await run_agent(
                agent,
                prompt,
                "test",
            )

    results = await asyncio.gather(
        *[
            limited_request(f"Email {i}")
            for i in range(6)
        ]
    )

    assert results == ["SUCCESS"] * 6

    assert peak_active == 2

    assert active == 0


# --------------------------------------------------
# TEST 28: Cancelling one concurrent request
# does not cancel other requests
# --------------------------------------------------

async def test_concurrent_cancellation_isolation():

    cancelled_request_started = asyncio.Event()
    healthy_request_started = asyncio.Event()
    release_healthy_request = asyncio.Event()
    cancelled_request_cleaned_up = asyncio.Event()

    fallback_calls = []

    async def primary(messages, info):

        prompt = extract_test_prompt(messages)

        if prompt == "Cancel me":

            cancelled_request_started.set()

            try:

                await asyncio.Event().wait()

            finally:

                cancelled_request_cleaned_up.set()

        healthy_request_started.set()

        await release_healthy_request.wait()

        return text_response(
            f"Reply for {prompt}"
        )

    async def fallback(messages, info):

        fallback_calls.append(
            extract_test_prompt(messages)
        )

        return success_response()

    agent = create_timeout_test_agent(
        primary,
        fallback,
        request_timeout=5.0,
    )

    cancelled_task = asyncio.create_task(
        run_agent(
            agent,
            "Cancel me",
            "test",
        )
    )

    healthy_task = asyncio.create_task(
        run_agent(
            agent,
            "Keep me running",
            "test",
        )
    )

    try:

        await asyncio.wait_for(
            cancelled_request_started.wait(),
            timeout=2.0,
        )

        await asyncio.wait_for(
            healthy_request_started.wait(),
            timeout=2.0,
        )

        cancelled_task.cancel()

        with pytest.raises(asyncio.CancelledError):
            await cancelled_task

        assert cancelled_task.cancelled()

        assert cancelled_request_cleaned_up.is_set()

        # The other request must still be alive.
        assert not healthy_task.done()

        release_healthy_request.set()

        result = await asyncio.wait_for(
            healthy_task,
            timeout=2.0,
        )

        assert result == "Reply for Keep me running"

        assert fallback_calls == []

    finally:

        for task in (cancelled_task, healthy_task):

            if not task.done():
                task.cancel()

        await asyncio.gather(
            cancelled_task,
            healthy_task,
            return_exceptions=True,
        )


# --------------------------------------------------
# TEST 29: Provider retry-after is respected
# --------------------------------------------------

async def test_short_retry_after_is_respected(
    monkeypatch,
):

    monkeypatch.setattr(
        settings,
        "ai_max_delay_seconds",
        0.5,
    )

    call_times = []

    retry_after = 0.1

    async def primary(messages, info):

        call_times.append(perf_counter())

        if len(call_times) == 1:

            raise ModelRateLimitError(
                "primary",
                "Simulated temporary rate limit",
                retry_after=retry_after,
            )

        return success_response()

    agent = create_timeout_test_agent(
        primary,
        unexpected_fallback,
        request_timeout=5.0,
    )

    result = await run_agent(
        agent,
        "Test provider retry-after",
        "test",
    )

    assert result == "SUCCESS"

    assert len(call_times) == 2

    actual_delay = (
        call_times[1] - call_times[0]
    )

    # Allow a small timing tolerance.
    assert actual_delay >= 0.09


# --------------------------------------------------
# TEST 30: Long retry-after activates fallback
# --------------------------------------------------

async def test_long_retry_after_activates_fallback():

    calls = []

    async def primary(messages, info):

        calls.append("primary")

        raise ModelRateLimitError(
            "primary",
            "Simulated long rate limit",
            retry_after=60.0,
        )

    async def fallback(messages, info):

        calls.append("fallback")

        return success_response()

    agent = create_timeout_test_agent(
        primary,
        fallback,
        request_timeout=5.0,
    )

    result = await run_agent(
        agent,
        "Test long retry-after",
        "test",
    )

    assert result == "SUCCESS"

    # Do not retry the primary model.
    assert calls == [
        "primary",
        "fallback",
    ]


# --------------------------------------------------
# TEST 31: Long retry-after without fallback
# --------------------------------------------------

async def test_long_retry_after_without_fallback(
    monkeypatch,
):

    monkeypatch.setattr(
        settings,
        "ai_fallback_enabled",
        False,
    )

    calls = []

    async def primary(messages, info):

        calls.append("primary")

        raise ModelRateLimitError(
            "primary",
            "Simulated long rate limit",
            retry_after=60.0,
        )

    agent = create_timeout_test_agent(
        primary,
        unexpected_fallback,
        request_timeout=5.0,
    )

    with pytest.raises(AIServiceUnavailable):

        await run_agent(
            agent,
            "Test long retry-after without fallback",
            "test",
        )

    assert calls == ["primary"]


# --------------------------------------------------
# TEST 32: Logical request budget is enforced
# --------------------------------------------------

async def test_logical_request_limit_enforced(
    monkeypatch,
):

    monkeypatch.setattr(
        settings,
        "ai_request_limit",
        2,
    )

    model_calls = []
    tool_calls = []

    async def primary(messages, info):

        model_calls.append("primary")

        # The fake model continually requests a tool
        # instead of returning a final answer.
        return ModelResponse(
            parts=[
                ToolCallPart(
                    tool_name="lookup",
                    args={"query": "test"},
                    tool_call_id=(
                        f"call-{len(model_calls)}"
                    ),
                )
            ]
        )

    agent = create_timeout_test_agent(
        primary,
        unexpected_fallback,
        request_timeout=5.0,
    )

    @agent.tool_plain
    def lookup(query: str) -> str:

        tool_calls.append(query)

        return "Test knowledge-base result"

    with pytest.raises(AIServiceUnavailable) as error:

        await run_agent(
            agent,
            "Test logical request budget",
            "test",
        )

    assert isinstance(
        error.value.__cause__,
        UsageLimitExceeded,
    )

    # The model cannot make a third logical request.
    assert len(model_calls) == 2

    assert len(tool_calls) == 2


# --------------------------------------------------
# TEST 33: Retry and fallback do not individually
# consume the logical request budget
# --------------------------------------------------

async def test_retries_within_one_logical_request(
    monkeypatch,
):

    monkeypatch.setattr(
        settings,
        "ai_request_limit",
        1,
    )

    calls = []

    async def primary(messages, info):

        calls.append("primary")

        raise overloaded_error("primary")

    async def fallback(messages, info):

        calls.append("fallback")

        return success_response()

    agent = create_timeout_test_agent(
        primary,
        fallback,
        request_timeout=5.0,
    )

    result = await run_agent(
        agent,
        "Test retries within logical budget",
        "test",
    )

    assert result == "SUCCESS"

    # Three physical attempts can occur
    # within one logical model request.
    assert calls == [
        "primary",
        "primary",
        "fallback",
    ]
