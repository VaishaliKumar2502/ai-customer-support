import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic_ai.exceptions import (
    ModelHTTPError,
)
from pydantic_ai.messages import (
    ModelResponse,
    TextPart,
)

from app.ai.resilience import (
    AIServiceUnavailable,
    log_attempts,
    run_agent,
)

# --------------------------------------------------
# Failed attempt logging
# --------------------------------------------------


def test_failed_attempt_logs_diagnostics(
    caplog,
):

    attempt = SimpleNamespace(
        model_name="primary",
        provider_name="google",
        kind="retry",
        outcome="error",
        error=ModelHTTPError(
            status_code=503,
            model_name="primary",
            body={"error": "Simulated provider failure"},
        ),
        retry_after=2.0,
        duration=0.1,
    )

    with caplog.at_level(
        logging.WARNING,
        logger="app.ai.resilience",
    ):
        log_attempts(
            [attempt],
            "classification",
        )

    assert "operation=classification" in caplog.text
    assert "model=primary" in caplog.text
    assert "kind=retry" in caplog.text
    assert "status_code=503" in caplog.text
    assert "retry_after=2.0" in caplog.text


def test_attempt_logging_redacts_sensitive_body(
    caplog,
):

    sensitive_value = "TEST-SECRET-DO-NOT-LOG"

    attempt = SimpleNamespace(
        model_name="primary",
        kind="retry",
        error=ModelHTTPError(
            status_code=503,
            model_name="primary",
            body={"customer_data": sensitive_value},
        ),
        retry_after=None,
    )

    with caplog.at_level(
        logging.WARNING,
        logger="app.ai.resilience",
    ):
        log_attempts(
            [attempt],
            "support_reply",
        )

    assert "status_code=503" in caplog.text

    assert sensitive_value not in caplog.text


@pytest.mark.parametrize(
    "attempts",
    [None, []],
)
def test_empty_attempts_do_not_raise(
    caplog,
    attempts,
):

    log_attempts(
        attempts,
        "classification",
    )

    assert "ai_attempt" not in caplog.text


# --------------------------------------------------
# Agent execution logging
# --------------------------------------------------


def make_fake_result(
    finish_reason="stop",
):

    response = ModelResponse(
        parts=[TextPart("SUCCESS")],
        model_name="fake-model",
        finish_reason=finish_reason,
    )

    return SimpleNamespace(
        output="SUCCESS",
        response=response,
        all_messages=lambda: [response],
    )


@pytest.mark.asyncio
async def test_success_logs_latency_and_model(
    caplog,
):

    fake_agent = SimpleNamespace(run=AsyncMock(return_value=make_fake_result()))

    sensitive_prompt = "PRIVATE-CUSTOMER-EMAIL"

    with caplog.at_level(
        logging.INFO,
        logger="app.ai.resilience",
    ):
        result = await run_agent(
            fake_agent,
            sensitive_prompt,
            "classification",
        )

    assert result == "SUCCESS"

    assert "ai_started" in caplog.text
    assert "ai_success" in caplog.text
    assert "final_model=fake-model" in caplog.text
    assert "latency_seconds=" in caplog.text
    assert "retries=0" in caplog.text
    assert "fallbacks=0" in caplog.text

    assert sensitive_prompt not in caplog.text


@pytest.mark.asyncio
async def test_failure_logging_is_safe(
    caplog,
):

    sensitive_value = "PRIVATE-API-SECRET"

    fake_agent = SimpleNamespace(
        run=AsyncMock(
            side_effect=ModelHTTPError(
                status_code=401,
                model_name="fake-model",
                body={"error": sensitive_value},
            )
        )
    )

    with (
        caplog.at_level(
            logging.INFO,
            logger="app.ai.resilience",
        ),
        pytest.raises(AIServiceUnavailable) as error,
    ):
        await run_agent(
            fake_agent,
            "Test prompt",
            "classification",
        )

    assert "ai_failure" in caplog.text
    assert "status_code=401" in caplog.text
    assert "latency_seconds=" in caplog.text

    assert sensitive_value not in caplog.text
    assert sensitive_value not in str(error.value)


# --------------------------------------------------
# Safety refusal must not be returned as success
# --------------------------------------------------


@pytest.mark.asyncio
async def test_content_filter_is_not_success(
    caplog,
):

    fake_agent = SimpleNamespace(
        run=AsyncMock(return_value=make_fake_result(finish_reason="content_filter"))
    )

    with (
        caplog.at_level(
            logging.INFO,
            logger="app.ai.resilience",
        ),
        pytest.raises(
            AIServiceUnavailable,
            match="Model safety refusal",
        ),
    ):
        await run_agent(
            fake_agent,
            "Test prompt",
            "support_reply",
        )

    assert "ai_success" not in caplog.text

    fake_agent.run.assert_awaited_once()


# --------------------------------------------------
# Additional defensive logging coverage
# --------------------------------------------------


def test_unrecognized_error_text(caplog):

    attempt = SimpleNamespace(
        model_name="primary",
        kind="retry",
        error="Unstructured provider failure",
    )

    with caplog.at_level(
        logging.WARNING,
        logger="app.ai.resilience",
    ):
        log_attempts(
            [attempt],
            "classification",
        )

    assert "error_type=unknown" in caplog.text

    assert "status_code=None" in caplog.text


def test_status_code_extracted_from_string(
    caplog,
):

    attempt = SimpleNamespace(
        model_name="primary",
        kind="retry",
        error=("ModelHTTPError: status_code=503 PRIVATE-PROVIDER-CONTENT"),
    )

    with caplog.at_level(
        logging.WARNING,
        logger="app.ai.resilience",
    ):
        log_attempts(
            [attempt],
            "classification",
        )

    assert "error_type=ModelHTTPError" in caplog.text

    assert "status_code=503" in caplog.text

    assert "PRIVATE-PROVIDER-CONTENT" not in caplog.text


@pytest.mark.asyncio
async def test_missing_model_name_and_unknown_attempt_kind(
    monkeypatch,
    caplog,
):

    import app.ai.resilience as resilience_module

    response = ModelResponse(
        parts=[TextPart("SUCCESS")],
        model_name=None,
        finish_reason="stop",
    )

    attempt = SimpleNamespace(
        model_name="fake-model",
        kind="unknown-kind",
        error=None,
        retry_after=None,
    )

    monkeypatch.setattr(
        response,
        "failed_attempts",
        [attempt],
    )

    result = SimpleNamespace(
        output="SUCCESS",
        response=response,
        all_messages=lambda: [response],
    )

    fake_agent = SimpleNamespace(run=AsyncMock(return_value=result))

    with caplog.at_level(
        logging.INFO,
        logger="app.ai.resilience",
    ):
        output = await resilience_module.run_agent(
            fake_agent,
            "Test prompt",
            "test",
        )

    assert output == "SUCCESS"

    assert "models_used=[]" in caplog.text

    assert "retries=0" in caplog.text

    assert "fallbacks=0" in caplog.text


@pytest.mark.asyncio
async def test_custom_stage_budget_and_dependencies_forwarded(monkeypatch):
    from app.ai import resilience as module

    monkeypatch.setattr(module.settings, "ai_request_limit", 10)
    fake_agent = SimpleNamespace(run=AsyncMock(return_value=make_fake_result()))
    deps = object()
    assert (
        await run_agent(
            fake_agent, "Synthetic prompt", "support_plan", deps=deps, request_limit=2
        )
        == "SUCCESS"
    )
    kwargs = fake_agent.run.await_args.kwargs
    assert kwargs["deps"] is deps
    assert kwargs["usage_limits"].request_limit == 2
    with pytest.raises(ValueError, match="Invalid agent request budget"):
        await run_agent(
            fake_agent, "Synthetic prompt", "support_plan", request_limit=11
        )
    assert fake_agent.run.await_count == 1
