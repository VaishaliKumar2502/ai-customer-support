import asyncio
import threading
from unittest.mock import Mock

import pytest

from app.blocking_io import blocking_resource, run_blocking

pytestmark = pytest.mark.asyncio


async def test_blocking_call_does_not_freeze_event_loop():
    started = threading.Event()
    release = threading.Event()

    def work():
        started.set()
        if not release.wait(5):
            raise TimeoutError("Test failed to release thread")
        return 42

    task = asyncio.create_task(run_blocking(work))
    try:
        assert await asyncio.to_thread(started.wait, 2)
        assert not task.done()
        release.set()
        assert await asyncio.wait_for(task, 2) == 42
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)


async def test_cancel_waits_for_active_io_even_after_repeated_cancel():
    started = threading.Event()
    release = threading.Event()
    finished = threading.Event()

    def work():
        started.set()
        try:
            if not release.wait(5):
                raise TimeoutError("Test failed to release thread")
        finally:
            finished.set()

    task = asyncio.create_task(run_blocking(work))
    try:
        assert await asyncio.to_thread(started.wait, 2)
        task.cancel()
        await asyncio.sleep(0)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        assert not finished.is_set()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert finished.is_set()
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)


async def test_cancelled_io_failure_does_not_replace_cancellation():
    started = threading.Event()
    release = threading.Event()

    def work():
        started.set()
        release.wait(5)
        raise OSError("Simulated transport failure")

    task = asyncio.create_task(run_blocking(work))
    try:
        assert await asyncio.to_thread(started.wait, 2)
        task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)


async def test_resource_creation_use_and_close_share_one_thread():
    thread_ids = []
    resource = Mock()

    def create():
        thread_ids.append(threading.get_ident())
        return resource

    resource.close.side_effect = lambda: thread_ids.append(threading.get_ident())
    async with blocking_resource(create) as opened:
        assert opened is resource
        thread_ids.append(await run_blocking(threading.get_ident))
    assert len(set(thread_ids)) == 1
    assert thread_ids[0] != threading.get_ident()
    resource.close.assert_called_once()


async def test_cancellation_during_open_closes_resource_without_using_it():
    started = threading.Event()
    release = threading.Event()
    resource = Mock()
    used = False

    def create():
        started.set()
        if not release.wait(5):
            raise TimeoutError("Test failed to release thread")
        return resource

    async def use():
        nonlocal used
        async with blocking_resource(create):
            used = True

    task = asyncio.create_task(use())
    try:
        assert await asyncio.to_thread(started.wait, 2)
        task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert not used
        resource.close.assert_called_once()
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)
