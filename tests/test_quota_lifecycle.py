import asyncio
from unittest.mock import AsyncMock

import pytest

from app.ai.quota_store import PostgresQuotaStore, QuotaStorageUnavailable
from app.config import settings

pytestmark = pytest.mark.asyncio


async def test_cooldown_write_timeout_fails_closed(monkeypatch):
    store = PostgresQuotaStore()
    monkeypatch.setattr(settings, "ai_quota_db_timeout_seconds", 0.01)

    async def slow_write(*args):
        await asyncio.sleep(10)

    monkeypatch.setattr(store, "_persist_cooldown", slow_write)
    with pytest.raises(QuotaStorageUnavailable, match="timed out"):
        await store.set_cooldown("primary", 60)


async def test_cooldown_write_cancellation_propagates(monkeypatch):
    store = PostgresQuotaStore()
    started = asyncio.Event()

    async def slow_write(*args):
        started.set()
        await asyncio.sleep(10)

    monkeypatch.setattr(store, "_persist_cooldown", slow_write)
    task = asyncio.create_task(store.set_cooldown("primary", 60))
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize("seconds", [0, -1, float("nan"), float("inf")])
async def test_invalid_cooldown_never_writes(monkeypatch, seconds):
    store = PostgresQuotaStore()
    write = AsyncMock()
    monkeypatch.setattr(store, "_persist_cooldown", write)
    with pytest.raises(ValueError):
        await store.set_cooldown("primary", seconds)
    write.assert_not_awaited()


async def test_retention_must_cover_quota_window(monkeypatch):
    monkeypatch.setattr(settings, "ai_quota_retention_days", 3)
    monkeypatch.setattr(settings, "ai_rate_limit_window_seconds", 3 * 86400)
    conn = AsyncMock()
    with pytest.raises(QuotaStorageUnavailable, match="retention"):
        await PostgresQuotaStore()._ensure_policy(conn)
    conn.execute.assert_not_awaited()


async def test_complete_reservation_timeout_fails_closed(monkeypatch):
    store = PostgresQuotaStore()
    monkeypatch.setattr(settings, "ai_quota_db_timeout_seconds", 0.01)
    settled = asyncio.Event()

    async def slow_reserve(*args):
        try:
            await asyncio.sleep(10)
        finally:
            settled.set()

    monkeypatch.setattr(store, "_reserve", slow_reserve)
    with pytest.raises(QuotaStorageUnavailable) as error:
        await store.reserve("primary", 100)
    assert error.value.reason == "quota-storage-timeout"
    assert settled.is_set()


async def test_reservation_external_cancellation_propagates(monkeypatch):
    store = PostgresQuotaStore()
    started = asyncio.Event()

    async def slow_reserve(*args):
        started.set()
        await asyncio.sleep(10)

    monkeypatch.setattr(store, "_reserve", slow_reserve)
    task = asyncio.create_task(store.reserve("primary", 100))
    try:
        await asyncio.wait_for(started.wait(), timeout=2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
