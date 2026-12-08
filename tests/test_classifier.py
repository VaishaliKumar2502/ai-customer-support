
from unittest.mock import AsyncMock

import pytest

import app.ai.classifier as classifier_module

from app.ai.schemas import Classification
from app.ai.resilience import AIServiceUnavailable


pytestmark = pytest.mark.asyncio


async def test_classifier_returns_structured_result(
    monkeypatch,
):

    question = (
        "I weigh 90 kg. "
        "Which paddle board should I buy?"
    )

    expected = Classification(
        section="paddle-boards",
        language="English",
        needs_human=False,
        reason="Product recommendation request.",
        acknowledgement=(
            "Thank you for your message. "
            "A colleague will review your request."
        ),
    )

    run_mock = AsyncMock(
        return_value=expected
    )

    monkeypatch.setattr(
        classifier_module,
        "run_agent",
        run_mock,
    )

    result = await classifier_module.classify(
        question
    )

    assert isinstance(result, Classification)
    assert result == expected
    assert result.section == "paddle-boards"
    assert result.needs_human is False

    run_mock.assert_awaited_once_with(
        classifier_module.classifier,
        question,
        operation="classification",
    )


async def test_classifier_propagates_service_failure(
    monkeypatch,
):

    run_mock = AsyncMock(
        side_effect=AIServiceUnavailable(
            "Simulated classifier outage"
        )
    )

    monkeypatch.setattr(
        classifier_module,
        "run_agent",
        run_mock,
    )

    with pytest.raises(
        AIServiceUnavailable,
        match="Simulated classifier outage",
    ):

        await classifier_module.classify(
            "My shelving unit is damaged."
        )

    run_mock.assert_awaited_once()


async def test_classifier_propagates_programming_error(
    monkeypatch,
):

    run_mock = AsyncMock(
        side_effect=ValueError(
            "Simulated programming error"
        )
    )

    monkeypatch.setattr(
        classifier_module,
        "run_agent",
        run_mock,
    )

    with pytest.raises(
        ValueError,
        match="Simulated programming error",
    ):

        await classifier_module.classify(
            "Test customer message"
        )

    run_mock.assert_awaited_once()


# What do these three tests verify?
# 1. Successful classification - Correctly passes the prompt and returns the structured response
# 2. Technical AI failure - Correctly propagates a service failure to the decision layer
# 3. Programming error - Does not silently hide application bugs