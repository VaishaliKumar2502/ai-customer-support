import os
from uuid import uuid4

import psycopg
import pytest
import pytest_asyncio
from psycopg.rows import dict_row

from app.ai.quota_store import PostgresQuotaStore, QuotaStorageUnavailable
from app.config import settings

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("RUN_DB_INTEGRATION") != "1",
        reason="Database integration tests are opt-in",
    ),
]


async def connect():
    return await psycopg.AsyncConnection.connect(
        settings.database_url, autocommit=True, row_factory=dict_row, connect_timeout=5
    )


@pytest_asyncio.fixture
async def namespace(monkeypatch):
    name = f"lifecycle-{uuid4().hex}"
    other = f"lifecycle-{uuid4().hex}"
    monkeypatch.setattr(settings, "ai_quota_namespace", name)
    monkeypatch.setattr(settings, "ai_requests_per_minute", 12)
    monkeypatch.setattr(settings, "ai_tokens_per_minute", 200_000)
    monkeypatch.setattr(settings, "ai_requests_per_day", 400)
    monkeypatch.setattr(settings, "ai_rate_limit_window_seconds", 60.0)
    monkeypatch.setattr(settings, "ai_quota_retention_days", 7)
    try:
        yield name, other
    finally:
        async with await connect() as conn, conn.transaction():
            for ns in (name, other):
                await conn.execute(
                    "DELETE FROM public.ai_quota_attempts WHERE namespace = %s", (ns,)
                )
                await conn.execute(
                    "DELETE FROM public.ai_quota_state WHERE namespace = %s", (ns,)
                )
                await conn.execute(
                    "DELETE FROM public.ai_quota_policy WHERE namespace = %s", (ns,)
                )


async def test_conflicting_worker_policy_fails_closed(namespace, monkeypatch):
    store = PostgresQuotaStore()
    assert (await store.reserve("primary", 100)).admitted
    monkeypatch.setattr(settings, "ai_requests_per_minute", 13)
    with pytest.raises(
        QuotaStorageUnavailable, match="Conflicting shared quota policy"
    ):
        await store.reserve("primary", 100)
    with pytest.raises(QuotaStorageUnavailable):
        await store.cleanup_expired_attempts()
    async with await connect() as conn:
        cursor = await conn.execute(
            "SELECT count(*) AS n FROM public.ai_quota_attempts WHERE namespace = %s",
            (namespace[0],),
        )
        assert (await cursor.fetchone())["n"] == 1
    monkeypatch.setattr(settings, "ai_requests_per_minute", 12)
    assert (await store.reserve("primary", 100)).admitted


async def test_cleanup_keeps_recent_attempts_other_namespaces_and_cooldown(
    namespace, monkeypatch
):
    name, other = namespace
    store = PostgresQuotaStore()
    assert (await store.reserve("primary", 100)).admitted
    assert (await store.reserve("primary", 100)).admitted
    await store.set_cooldown("primary", 120)
    monkeypatch.setattr(settings, "ai_quota_namespace", other)
    assert (await store.reserve("primary", 100)).admitted
    monkeypatch.setattr(settings, "ai_quota_namespace", name)
    async with await connect() as conn:
        await conn.execute(
            """
            UPDATE public.ai_quota_attempts
            SET admitted_at = clock_timestamp() - interval '8 days'
            WHERE id = (SELECT min(id) FROM public.ai_quota_attempts WHERE namespace = %s)
               OR namespace = %s
            """,
            (name, other),
        )
    assert await store.cleanup_expired_attempts() == 1
    assert await store.cleanup_expired_attempts() == 0
    async with await connect() as conn:
        cursor = await conn.execute(
            """
            SELECT namespace, count(*) AS n FROM public.ai_quota_attempts
            WHERE namespace IN (%s, %s) GROUP BY namespace
            """,
            (name, other),
        )
        assert {row["namespace"]: row["n"] for row in await cursor.fetchall()} == {
            name: 1,
            other: 1,
        }
    assert (await store.reserve("primary", 100)).reason == "cooldown"


async def test_cooldown_cannot_be_shortened_and_recovers(namespace):
    store = PostgresQuotaStore()
    await store.set_cooldown("primary", 120)
    await store.set_cooldown("primary", 1)
    decision = await store.reserve("primary", 100)
    assert not decision.admitted
    assert decision.reason == "cooldown"
    assert decision.retry_after > 60
    assert (await store.reserve("fallback", 100)).admitted
    async with await connect() as conn:
        await conn.execute(
            """
            UPDATE public.ai_quota_state
            SET cooldown_until = clock_timestamp() - interval '1 second'
            WHERE namespace = %s AND model_id = 'primary'
            """,
            (namespace[0],),
        )
    assert (await store.reserve("primary", 100)).admitted
