from unittest.mock import AsyncMock, Mock

import pytest

from app import poller

pytestmark = pytest.mark.asyncio


@pytest.fixture
def mocked_poller(monkeypatch):

    gmail = Mock()

    gmail.list_new_message_ids.return_value = []

    database = Mock()

    database.recover_expired_events.return_value = 0

    database.list_retryable_failed_message_ids.return_value = []

    database.list_due_deferred_message_ids.return_value = []

    handler = AsyncMock()

    monkeypatch.setattr(
        poller,
        "Gmail",
        Mock(return_value=gmail),
    )

    monkeypatch.setattr(
        poller,
        "db",
        database,
    )

    monkeypatch.setattr(
        poller,
        "handle_message",
        handler,
    )

    monkeypatch.setattr(poller, "reconcile_deliveries_async", AsyncMock())

    return gmail, database, handler


async def test_empty_poll(mocked_poller):

    _gmail, _database, handler = mocked_poller

    count = await poller.poll_once()

    assert count == 0

    handler.assert_not_awaited()


async def test_new_emails_are_processed(mocked_poller):

    gmail, _database, handler = mocked_poller

    gmail.list_new_message_ids.return_value = [
        "new-1",
        "new-2",
    ]

    count = await poller.poll_once()

    assert count == 2

    assert [call.args[1] for call in handler.await_args_list] == [
        "new-1",
        "new-2",
    ]


async def test_deferred_emails_discovered_without_gmail_search(
    mocked_poller,
):

    _gmail, database, handler = mocked_poller

    database.list_due_deferred_message_ids.return_value = [
        "deferred-1",
        "deferred-2",
    ]

    count = await poller.poll_once()

    assert count == 2

    assert [call.args[1] for call in handler.await_args_list] == [
        "deferred-1",
        "deferred-2",
    ]


async def test_duplicate_ids_processed_once(
    mocked_poller,
):

    gmail, database, handler = mocked_poller

    database.list_due_deferred_message_ids.return_value = [
        "deferred-1",
        "shared",
    ]

    gmail.list_new_message_ids.return_value = [
        "shared",
        "new-1",
    ]

    count = await poller.poll_once()

    assert count == 3

    assert [call.args[1] for call in handler.await_args_list] == [
        "deferred-1",
        "shared",
        "new-1",
    ]


async def test_failed_email_does_not_stop_poll(
    mocked_poller,
):

    gmail, _database, handler = mocked_poller

    gmail.list_new_message_ids.return_value = [
        "first",
        "second",
        "third",
    ]

    handler.side_effect = [
        RuntimeError("Simulated failure"),
        None,
        None,
    ]

    count = await poller.poll_once()

    assert count == 3

    assert handler.await_count == 3


async def test_cancellation_stops_poll(
    mocked_poller,
):

    import asyncio

    gmail, _database, handler = mocked_poller

    gmail.list_new_message_ids.return_value = [
        "first",
        "second",
    ]

    handler.side_effect = asyncio.CancelledError()

    with pytest.raises(asyncio.CancelledError):
        await poller.poll_once()

    assert handler.await_count == 1


async def test_recovery_runs_before_discovery(
    mocked_poller,
):

    _gmail, database, _handler = mocked_poller

    operations = []

    def recover(**kwargs):

        operations.append("recover")

        return 1

    def discover():

        operations.append("discover")

        return []

    database.recover_expired_events.side_effect = recover

    database.list_due_deferred_message_ids.side_effect = discover

    await poller.poll_once()

    assert operations == [
        "recover",
        "discover",
    ]


async def test_failed_messages_discovered(
    mocked_poller,
):

    _gmail, database, handler = mocked_poller

    database.list_retryable_failed_message_ids.return_value = [
        "failed-1",
        "failed-2",
    ]

    count = await poller.poll_once()

    assert count == 2

    assert [call.args[1] for call in handler.await_args_list] == [
        "failed-1",
        "failed-2",
    ]


async def test_deduplicate_all_discovery_sources(
    mocked_poller,
):

    gmail, database, handler = mocked_poller

    database.list_due_deferred_message_ids.return_value = [
        "shared",
        "deferred",
    ]

    database.list_retryable_failed_message_ids.return_value = [
        "shared",
        "failed",
    ]

    gmail.list_new_message_ids.return_value = [
        "shared",
        "new",
    ]

    count = await poller.poll_once()

    assert count == 4

    assert [call.args[1] for call in handler.await_args_list] == [
        "shared",
        "deferred",
        "failed",
        "new",
    ]


async def test_poller_closes_transport_on_discovery_failure(mocked_poller):
    gmail, _database, handler = mocked_poller
    gmail.list_new_message_ids.side_effect = TimeoutError("discovery failed")
    with pytest.raises(TimeoutError):
        await poller.poll_once()
    gmail.close.assert_called_once()
    handler.assert_not_awaited()


async def test_cancelled_discovery_drains_before_transport_close(mocked_poller):
    import asyncio
    import threading

    gmail, _database, handler = mocked_poller
    started = threading.Event()
    release = threading.Event()
    operations = []

    def discover():
        started.set()
        if not release.wait(5):
            raise TimeoutError("Test did not release discovery")
        operations.append("discovery-finished")
        return ["incoming"]

    gmail.list_new_message_ids.side_effect = discover
    gmail.close.side_effect = lambda: operations.append("closed")
    task = asyncio.create_task(poller.poll_once())
    try:
        assert await asyncio.to_thread(started.wait, 2)
        task.cancel()
        await asyncio.sleep(0)
        gmail.close.assert_not_called()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert operations == ["discovery-finished", "closed"]
        handler.assert_not_awaited()
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)


async def test_unattended_worker_is_blocked_for_controlled_release(monkeypatch):
    main = AsyncMock()
    monkeypatch.setattr(poller, "main", main)
    with pytest.raises(RuntimeError, match="Unattended email delivery is disabled"):
        await poller.run_worker()
    main.assert_not_awaited()
