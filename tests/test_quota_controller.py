
from unittest.mock import AsyncMock

import asyncio
import pytest

from app.ai.quota_store import (
    QuotaDecision,
    QuotaStorageUnavailable,
)

from app.ai.quota_controller import (
    PostgresQuotaController,
    QuotaDeferred,
)


pytestmark = pytest.mark.asyncio


def make_store(*decisions):

    store = AsyncMock()

    store.reserve.side_effect = decisions

    return store


async def test_admission_success():

    store = make_store(
        QuotaDecision(
            True,
            "admitted",
            0,
        )
    )

    controller = PostgresQuotaController(
        store=store,
        max_wait_seconds=1,
    )

    await controller.acquire(
        "primary",
        100,
    )

    store.reserve.assert_awaited_once_with(
        "primary",
        100,
    )


@pytest.mark.parametrize(
    "reason",
    ["rpm", "tpm", "cooldown"],
)
async def test_temporary_quota_wait_then_success(
    reason,
):

    store = make_store(
        QuotaDecision(
            False,
            reason,
            0.01,
        ),
        QuotaDecision(
            True,
            "admitted",
            0,
        ),
    )

    controller = PostgresQuotaController(
        store=store,
        max_wait_seconds=1,
    )

    await controller.acquire(
        "primary",
        100,
    )

    assert store.reserve.await_count == 2


@pytest.mark.parametrize(
    "reason",
    ["rpm", "tpm", "cooldown"],
)
async def test_wait_exceeds_budget(reason):

    store = make_store(
        QuotaDecision(
            False,
            reason,
            60,
        )
    )

    controller = PostgresQuotaController(
        store=store,
        max_wait_seconds=1,
    )

    with pytest.raises(QuotaDeferred) as error:

        await controller.acquire(
            "primary",
            100,
        )

    assert error.value.reason == reason
    assert error.value.retry_after == 60

    assert store.reserve.await_count == 1


async def test_daily_quota_defers_immediately():

    store = make_store(
        QuotaDecision(
            False,
            "daily-quota",
            3600,
        )
    )

    controller = PostgresQuotaController(
        store=store,
        max_wait_seconds=15,
    )

    with pytest.raises(QuotaDeferred) as error:

        await controller.acquire(
            "primary",
            100,
        )

    assert error.value.reason == "daily-quota"

    assert store.reserve.await_count == 1


async def test_oversized_request_is_rejected():

    store = make_store(
        QuotaDecision(
            False,
            "request-too-large",
            None,
        )
    )

    controller = PostgresQuotaController(
        store=store,
        max_wait_seconds=15,
    )

    with pytest.raises(QuotaDeferred) as error:

        await controller.acquire(
            "primary",
            500_000,
        )

    assert (
        error.value.reason
        == "request-too-large"
    )

    assert store.reserve.await_count == 1


async def test_zero_wait_budget():

    store = make_store(
        QuotaDecision(
            False,
            "rpm",
            0.01,
        )
    )

    controller = PostgresQuotaController(
        store=store,
        max_wait_seconds=0,
    )

    with pytest.raises(QuotaDeferred):

        await controller.acquire(
            "primary",
            100,
        )


async def test_database_failure_fails_closed():

    store = make_store(
        QuotaStorageUnavailable(
            "Simulated database outage"
        )
    )

    controller = PostgresQuotaController(
        store=store,
    )

    with pytest.raises(
        QuotaStorageUnavailable
    ):

        await controller.acquire(
            "primary",
            100,
        )

    assert store.reserve.await_count == 1


async def test_cancellation_while_waiting():

    store = AsyncMock()

    started = asyncio.Event()

    async def reserve(*args):

        started.set()

        return QuotaDecision(
            False,
            "rpm",
            5,
        )

    store.reserve.side_effect = reserve

    controller = PostgresQuotaController(
        store=store,
        max_wait_seconds=10,
    )

    task = asyncio.create_task(
        controller.acquire(
            "primary",
            100,
        )
    )

    try:

        await asyncio.wait_for(
            started.wait(),
            timeout=2,
        )

        task.cancel()

        with pytest.raises(
            asyncio.CancelledError
        ):
            await task

        assert task.cancelled()

        assert store.reserve.await_count == 1

    finally:

        if not task.done():

            task.cancel()

            await asyncio.gather(
                task,
                return_exceptions=True,
            )


async def test_negative_wait_is_invalid():

    with pytest.raises(ValueError):

        PostgresQuotaController(
            store=AsyncMock(),
            max_wait_seconds=-1,
        )


async def test_slow_database_respects_admission_deadline():

    store = AsyncMock()

    async def slow_reserve(*args):

        await asyncio.sleep(10)

        return QuotaDecision(
            True,
            "admitted",
            0,
        )

    store.reserve.side_effect = slow_reserve

    controller = PostgresQuotaController(
        store=store,
        max_wait_seconds=0.1,
    )

    with pytest.raises(QuotaDeferred) as error:

        await asyncio.wait_for(
            controller.acquire(
                "primary",
                100,
            ),
            timeout=2,
        )

    assert (
        error.value.reason
        == "admission-timeout"
    )


async def test_database_cancellation_releases_resources():

    store = AsyncMock()

    started = asyncio.Event()

    cleaned_up = asyncio.Event()

    async def slow_reserve(*args):

        started.set()

        try:

            await asyncio.sleep(10)

        finally:

            cleaned_up.set()

    store.reserve.side_effect = slow_reserve

    controller = PostgresQuotaController(
        store=store,
        max_wait_seconds=5,
    )

    task = asyncio.create_task(
        controller.acquire(
            "primary",
            100,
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


async def test_zero_wait_allows_immediate_admission():

    store = make_store(
        QuotaDecision(
            True,
            "admitted",
            0,
        )
    )

    controller = PostgresQuotaController(
        store=store,
        max_wait_seconds=0,
    )

    await controller.acquire(
        "primary",
        100,
    )

    assert store.reserve.await_count == 1


async def test_database_delay_consumes_wait_budget():

    store = AsyncMock()

    async def reserve(*args):

        await asyncio.sleep(0.1)

        return QuotaDecision(
            False,
            "rpm",
            0.2,
        )

    store.reserve.side_effect = reserve

    controller = PostgresQuotaController(
        store=store,
        max_wait_seconds=0.2,
    )

    with pytest.raises(QuotaDeferred) as error:

        await controller.acquire(
            "primary",
            100,
        )

    assert error.value.reason == "rpm"

    assert store.reserve.await_count == 1
