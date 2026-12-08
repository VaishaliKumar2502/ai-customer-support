
import asyncio

from unittest.mock import AsyncMock

import pytest

from app.config import settings

from app.ai.quota_controller import QuotaDeferred

import app.ai.workflow as workflow


pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def workflow_settings(monkeypatch):

    monkeypatch.setattr(
        settings,
        "ai_workflow_timeout_seconds",
        0.15,
    )


async def test_successful_workflow(monkeypatch):

    expected = object()

    mock_decide = AsyncMock(
        return_value=expected,
    )

    monkeypatch.setattr(
        workflow,
        "decide",
        mock_decide,
    )

    result = await workflow.decide_with_deadline(
        "Customer question",
        False,
    )

    assert result is expected

    mock_decide.assert_awaited_once_with(
        "Customer question",
        False,
    )


async def test_workflow_timeout_is_deferred(
    monkeypatch,
):

    async def slow_decide(*args):

        await asyncio.sleep(10)

    monkeypatch.setattr(
        workflow,
        "decide",
        slow_decide,
    )

    with pytest.raises(QuotaDeferred) as error:

        await workflow.decide_with_deadline(
            "Customer question",
            False,
        )

    assert error.value.reason == "workflow-timeout"


async def test_workflow_preserves_quota_deferral(
    monkeypatch,
):

    original = QuotaDeferred(
        "primary",
        "daily-quota",
        3600,
    )

    monkeypatch.setattr(
        workflow,
        "decide",
        AsyncMock(side_effect=original),
    )

    with pytest.raises(QuotaDeferred) as error:

        await workflow.decide_with_deadline(
            "Customer question",
            False,
        )

    assert error.value is original


async def test_workflow_preserves_programming_error(
    monkeypatch,
):

    monkeypatch.setattr(
        workflow,
        "decide",
        AsyncMock(
            side_effect=ValueError(
                "Unexpected error"
            ),
        ),
    )

    with pytest.raises(ValueError):

        await workflow.decide_with_deadline(
            "Customer question",
            False,
        )


async def test_internal_timeout_not_misclassified(
    monkeypatch,
):

    monkeypatch.setattr(
        workflow,
        "decide",
        AsyncMock(
            side_effect=TimeoutError(
                "Internal operation timeout"
            ),
        ),
    )

    with pytest.raises(
        TimeoutError,
        match="Internal operation timeout",
    ):

        await workflow.decide_with_deadline(
            "Customer question",
            False,
        )


async def test_workflow_cancellation_propagates(
    monkeypatch,
):

    started = asyncio.Event()

    cleaned_up = asyncio.Event()

    async def slow_decide(*args):

        started.set()

        try:

            await asyncio.sleep(10)

        finally:

            cleaned_up.set()

    monkeypatch.setattr(
        workflow,
        "decide",
        slow_decide,
    )

    monkeypatch.setattr(
        settings,
        "ai_workflow_timeout_seconds",
        10.0,
    )

    task = asyncio.create_task(
        workflow.decide_with_deadline(
            "Customer question",
            False,
        )
    )

    await asyncio.wait_for(
        started.wait(),
        timeout=2,
    )

    task.cancel()

    with pytest.raises(asyncio.CancelledError):

        await task

    assert cleaned_up.is_set()
