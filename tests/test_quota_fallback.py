"""Exercise the production capability stack without network or database access."""

import asyncio
from unittest.mock import AsyncMock

import pytest
from pydantic_ai import Agent
from pydantic_ai.exceptions import ModelOverloadedError, ModelRateLimitError
from pydantic_ai.messages import ModelResponse, TextPart
from pydantic_ai.models.function import FunctionModel

from app.ai import rate_limiter
from app.ai.deferral import build_deferral_plan
from app.ai.quota_controller import QuotaDeferred
from app.ai.quota_store import QuotaStorageUnavailable
from app.ai.resilience import AIServiceUnavailable, build_capabilities, run_agent
from app.config import settings

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def reliability_settings(monkeypatch):
    monkeypatch.setattr(settings, "ai_quota_backend", "postgres")
    monkeypatch.setattr(settings, "ai_rate_limit_enabled", True)
    monkeypatch.setattr(settings, "ai_fallback_enabled", True)
    monkeypatch.setattr(settings, "ai_max_attempts", 2)
    monkeypatch.setattr(settings, "ai_initial_delay_seconds", 0.001)
    monkeypatch.setattr(settings, "ai_max_delay_seconds", 0.01)
    monkeypatch.setattr(settings, "ai_run_timeout_seconds", 5.0)
    monkeypatch.setattr(settings, "ai_request_limit", 10)
    monkeypatch.setattr(settings, "ai_deferral_default_seconds", 60)
    monkeypatch.setattr(settings, "ai_deferral_min_seconds", 30)
    monkeypatch.setattr(settings, "ai_deferral_buffer_seconds", 5)


def make_stack(monkeypatch, denials, outcomes=None):
    """Use real FunctionModel/Agent hooks with a fake quota controller."""
    admissions = []
    calls = []
    operations = []
    outcomes = outcomes or {}

    async def serve(name):
        calls.append(name)
        operations.append(("model", name))
        error = outcomes.get(name)
        if error is not None:
            raise error
        return ModelResponse(parts=[TextPart(name)])

    async def primary(messages, info):
        return await serve("primary")

    async def fallback(messages, info):
        return await serve("fallback")

    first = FunctionModel(primary, model_name="primary")
    second = FunctionModel(fallback, model_name="fallback")
    ids = {first.model_id: "primary", second.model_id: "fallback"}
    controller = AsyncMock()

    async def acquire(model_id, tokens):
        assert tokens == 100
        name = ids[model_id]
        admissions.append(name)
        operations.append(("admission", name))
        denial = denials.get(name)
        if isinstance(denial, QuotaDeferred):
            raise QuotaDeferred(model_id, denial.reason, denial.retry_after)
        if denial is not None:
            raise denial

    async def cooldown(model_id, seconds):
        operations.append(("cooldown", ids[model_id]))
        assert seconds > 0

    controller.acquire.side_effect = acquire
    controller.store.set_cooldown.side_effect = cooldown
    monkeypatch.setattr(rate_limiter, "shared_quota_controller", controller)
    monkeypatch.setattr(rate_limiter, "estimate_input_tokens", lambda _: 100)
    agent = Agent(first, capabilities=build_capabilities(second))
    return agent, admissions, calls, operations, controller


@pytest.mark.parametrize("reason", ["rpm", "tpm", "cooldown", "daily-quota"])
async def test_local_denial_skips_primary_and_admits_fallback(monkeypatch, reason):
    agent, admissions, calls, _, _controller = make_stack(
        monkeypatch, {"primary": QuotaDeferred("primary", reason, 120)}
    )
    assert await run_agent(agent, "Test", "test") == "fallback"
    assert admissions == ["primary", "fallback"]
    assert calls == ["fallback"]


async def test_healthy_primary_admitted_once(monkeypatch):
    agent, admissions, calls, _, _controller = make_stack(monkeypatch, {})
    assert await run_agent(agent, "Test", "test") == "primary"
    assert admissions == calls == ["primary"]


async def test_both_local_denials_preserve_scheduler_deferral(monkeypatch):
    agent, admissions, calls, _, _controller = make_stack(
        monkeypatch,
        {
            "primary": QuotaDeferred("primary", "daily-quota", 120),
            "fallback": QuotaDeferred("fallback", "rpm", 30),
        },
    )
    with pytest.raises(QuotaDeferred) as captured:
        await run_agent(agent, "Test", "test")
    assert captured.value.reason == "model-quota-unavailable"
    assert captured.value.retry_after == 30
    plan = build_deferral_plan(captured.value)
    assert plan is not None
    assert plan.delay_seconds == 35
    assert admissions == ["primary", "fallback"]
    assert calls == []


async def test_mixed_provider_failure_and_local_denial_defers(monkeypatch):
    agent, admissions, calls, _, _controller = make_stack(
        monkeypatch,
        {"fallback": QuotaDeferred("fallback", "rpm", 120)},
        {"primary": ModelOverloadedError("primary", "Unavailable", retry_after=0.001)},
    )
    with pytest.raises(QuotaDeferred) as captured:
        await run_agent(agent, "Test", "test")
    assert captured.value.retry_after == 120
    assert admissions == ["primary", "primary", "fallback"]
    assert calls == ["primary", "primary"]


async def test_primary_local_denial_then_provider_failure_defers(monkeypatch):
    agent, admissions, calls, _, _controller = make_stack(
        monkeypatch,
        {"primary": QuotaDeferred("primary", "rpm", 120)},
        {
            "fallback": ModelOverloadedError(
                "fallback", "Unavailable", retry_after=0.001
            )
        },
    )
    with pytest.raises(QuotaDeferred) as captured:
        await run_agent(agent, "Test", "test")
    assert captured.value.retry_after == 120
    assert admissions == ["primary", "fallback", "fallback"]
    assert calls == ["fallback", "fallback"]


async def test_oversized_input_escalates_without_fallback(monkeypatch):
    agent, admissions, calls, _, _controller = make_stack(
        monkeypatch, {"primary": QuotaDeferred("primary", "request-too-large", None)}
    )
    with pytest.raises(AIServiceUnavailable, match="input exceeds token budget"):
        await run_agent(agent, "Test", "test")
    assert admissions == ["primary"]
    assert calls == []


async def test_storage_outage_fails_closed(monkeypatch):
    agent, admissions, calls, _, _controller = make_stack(
        monkeypatch, {"primary": QuotaStorageUnavailable("Database unavailable")}
    )
    with pytest.raises(QuotaStorageUnavailable) as captured:
        await run_agent(agent, "Test", "test")
    assert build_deferral_plan(captured.value) is not None
    assert admissions == ["primary"]
    assert calls == []


async def test_admission_timeout_does_not_probe_fallback(monkeypatch):
    agent, admissions, calls, _, _controller = make_stack(
        monkeypatch, {"primary": QuotaDeferred("primary", "admission-timeout", None)}
    )
    with pytest.raises(QuotaDeferred, match="admission-timeout"):
        await run_agent(agent, "Test", "test")
    assert admissions == ["primary"]
    assert calls == []


async def test_disabled_fallback_keeps_original_deferral(monkeypatch):
    monkeypatch.setattr(settings, "ai_fallback_enabled", False)
    agent, admissions, calls, _, _controller = make_stack(
        monkeypatch, {"primary": QuotaDeferred("primary", "rpm", 120)}
    )
    with pytest.raises(QuotaDeferred, match="rpm"):
        await run_agent(agent, "Test", "test")
    assert admissions == ["primary"]
    assert calls == []


async def test_provider_retry_and_fallback_still_reserve_each_attempt(monkeypatch):
    agent, admissions, calls, _, _controller = make_stack(
        monkeypatch,
        {},
        {"primary": ModelOverloadedError("primary", "Unavailable", retry_after=0.001)},
    )
    assert await run_agent(agent, "Test", "test") == "fallback"
    assert admissions == calls == ["primary", "primary", "fallback"]


async def test_provider_cooldown_persisted_before_fallback(monkeypatch):
    agent, admissions, calls, operations, controller = make_stack(
        monkeypatch,
        {},
        {"primary": ModelRateLimitError("primary", "Rate limited", retry_after=60)},
    )
    assert await run_agent(agent, "Test", "test") == "fallback"
    assert admissions == calls == ["primary", "fallback"]
    assert operations == [
        ("admission", "primary"),
        ("model", "primary"),
        ("cooldown", "primary"),
        ("admission", "fallback"),
        ("model", "fallback"),
    ]
    controller.store.set_cooldown.assert_awaited_once()


async def test_cooldown_storage_failure_stops_fallback(monkeypatch):
    agent, admissions, calls, _, controller = make_stack(
        monkeypatch,
        {},
        {"primary": ModelRateLimitError("primary", "Rate limited", retry_after=60)},
    )
    controller.store.set_cooldown.side_effect = QuotaStorageUnavailable("Unavailable")
    with pytest.raises(QuotaStorageUnavailable):
        await run_agent(agent, "Test", "test")
    assert admissions == calls == ["primary"]


async def test_concurrent_runs_keep_fallback_chain_isolated(monkeypatch):
    agent, admissions, calls, _, _controller = make_stack(
        monkeypatch, {"primary": QuotaDeferred("primary", "rpm", 120)}
    )
    results = await asyncio.gather(
        *(run_agent(agent, "Test", "test") for _ in range(4))
    )
    assert results == ["fallback"] * 4
    assert admissions.count("primary") == 4
    assert admissions.count("fallback") == 4
    assert calls == ["fallback"] * 4


async def test_storage_outage_after_primary_denial_stops_fallback(monkeypatch):
    agent, admissions, calls, _, _controller = make_stack(
        monkeypatch,
        {
            "primary": QuotaDeferred("primary", "rpm", 120),
            "fallback": QuotaStorageUnavailable("Database unavailable"),
        },
    )
    with pytest.raises(QuotaStorageUnavailable):
        await run_agent(agent, "Test", "test")
    assert admissions == ["primary", "fallback"]
    assert calls == []


async def test_cancellation_during_admission_does_not_fall_back(monkeypatch):
    agent, _admissions, calls, _, controller = make_stack(monkeypatch, {})
    started = asyncio.Event()

    async def wait_for_capacity(*args):
        started.set()
        await asyncio.Event().wait()

    controller.acquire.side_effect = wait_for_capacity
    task = asyncio.create_task(run_agent(agent, "Test", "test"))
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        controller.acquire.assert_awaited_once()
        assert calls == []
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


async def test_memory_backend_keeps_existing_admission(monkeypatch):
    monkeypatch.setattr(settings, "ai_quota_backend", "memory")
    memory = AsyncMock()
    monkeypatch.setattr(rate_limiter, "shared_rate_limiter", memory)
    agent, admissions, calls, _, controller = make_stack(monkeypatch, {})
    assert await run_agent(agent, "Test", "test") == "primary"
    memory.acquire.assert_awaited_once()
    controller.acquire.assert_not_awaited()
    assert admissions == []
    assert calls == ["primary"]
