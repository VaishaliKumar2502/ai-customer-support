
import asyncio
import os

from uuid import uuid4

import psycopg
import pytest

from psycopg.rows import dict_row

from app.config import settings


pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.integration,
    pytest.mark.skipif(
        os.getenv("RUN_DB_INTEGRATION") != "1",
        reason="Database integration tests are opt-in",
    ),
]


# --------------------------------------------------
# Database helpers
# --------------------------------------------------

async def connect():

    return await psycopg.AsyncConnection.connect(
        settings.database_url,
        autocommit=True,
        row_factory=dict_row,
        connect_timeout=5,
    )


async def reserve(
    conn,
    namespace,
    model="primary",
    tokens=100,
    rpm=12,
    tpm=200_000,
    rpd=400,
    window=60.0,
):

    cursor = await conn.execute(
        """
        SELECT *
        FROM public.reserve_ai_quota(
            %s, %s, %s, %s, %s, %s, %s
        )
        """,
        (
            namespace,
            model,
            tokens,
            rpm,
            tpm,
            rpd,
            window,
        ),
    )

    return await cursor.fetchone()


def make_test_namespace():
    return f"integration-test-{uuid4().hex}"


# --------------------------------------------------
# 1. Verify database migration
# --------------------------------------------------

async def test_quota_database_objects_exist():

    async with await connect() as conn:

        cursor = await conn.execute(
            """
            SELECT
                to_regclass(
                    'public.ai_quota_state'
                ) IS NOT NULL AS state_exists,

                to_regclass(
                    'public.ai_quota_attempts'
                ) IS NOT NULL AS attempts_exist,

                to_regprocedure(
                    'public.reserve_ai_quota(
                        text,
                        text,
                        integer,
                        integer,
                        integer,
                        integer,
                        double precision
                    )'
                ) IS NOT NULL AS function_exists
            """
        )

        row = await cursor.fetchone()

        assert row["state_exists"]
        assert row["attempts_exist"]
        assert row["function_exists"]


# --------------------------------------------------
# 2. Successful reservation
# --------------------------------------------------

async def test_postgres_admits_request():

    namespace = make_test_namespace()

    async with await connect() as conn:

        async with conn.transaction(
            force_rollback=True
        ):

            result = await reserve(
                conn,
                namespace,
            )

            assert result["admitted"] is True
            assert result["reason"] == "admitted"


# --------------------------------------------------
# 3. RPM enforcement
# --------------------------------------------------

async def test_postgres_enforces_rpm():

    namespace = make_test_namespace()

    async with await connect() as conn:

        async with conn.transaction(
            force_rollback=True
        ):

            first = await reserve(
                conn, namespace, rpm=2
            )

            second = await reserve(
                conn, namespace, rpm=2
            )

            third = await reserve(
                conn, namespace, rpm=2
            )

            assert first["admitted"] is True
            assert second["admitted"] is True

            assert third["admitted"] is False
            assert third["reason"] == "rpm"

            assert third["retry_after"] > 0


# --------------------------------------------------
# 4. TPM enforcement
# --------------------------------------------------

async def test_postgres_enforces_tpm():

    namespace = make_test_namespace()

    async with await connect() as conn:

        async with conn.transaction(
            force_rollback=True
        ):

            first = await reserve(
                conn,
                namespace,
                tokens=600,
                tpm=1000,
            )

            second = await reserve(
                conn,
                namespace,
                tokens=400,
                tpm=1000,
            )

            third = await reserve(
                conn,
                namespace,
                tokens=1,
                tpm=1000,
            )

            assert first["admitted"] is True
            assert second["admitted"] is True

            assert third["admitted"] is False
            assert third["reason"] == "tpm"


# --------------------------------------------------
# 5. Oversized individual request
# --------------------------------------------------

async def test_postgres_rejects_oversized_request():

    namespace = make_test_namespace()

    async with await connect() as conn:

        async with conn.transaction(
            force_rollback=True
        ):

            result = await reserve(
                conn,
                namespace,
                tokens=1001,
                tpm=1000,
            )

            assert result["admitted"] is False

            assert (
                result["reason"]
                == "request-too-large"
            )


# --------------------------------------------------
# 6. Daily request quota
# --------------------------------------------------

async def test_postgres_enforces_daily_quota():

    namespace = make_test_namespace()

    async with await connect() as conn:

        async with conn.transaction(
            force_rollback=True
        ):

            first = await reserve(
                conn, namespace, rpd=2
            )

            second = await reserve(
                conn, namespace, rpd=2
            )

            third = await reserve(
                conn, namespace, rpd=2
            )

            assert first["admitted"] is True
            assert second["admitted"] is True

            assert third["admitted"] is False
            assert third["reason"] == "daily-quota"

            assert third["retry_after"] > 0


# --------------------------------------------------
# 7. Model quota isolation
# --------------------------------------------------

async def test_postgres_separate_model_budgets():

    namespace = make_test_namespace()

    async with await connect() as conn:

        async with conn.transaction(
            force_rollback=True
        ):

            primary = await reserve(
                conn,
                namespace,
                model="primary",
                rpm=1,
            )

            blocked = await reserve(
                conn,
                namespace,
                model="primary",
                rpm=1,
            )

            fallback = await reserve(
                conn,
                namespace,
                model="fallback",
                rpm=1,
            )

            assert primary["admitted"] is True
            assert blocked["admitted"] is False
            assert fallback["admitted"] is True


# --------------------------------------------------
# 8. Rolling window expiry
# --------------------------------------------------

async def test_postgres_expired_requests_release_rpm():

    namespace = make_test_namespace()

    async with await connect() as conn:

        async with conn.transaction(
            force_rollback=True
        ):

            await reserve(
                conn,
                namespace,
                rpm=1,
            )

            # Simulate an older reservation without
            # waiting for an actual minute.
            await conn.execute(
                """
                UPDATE public.ai_quota_attempts

                SET admitted_at =
                    clock_timestamp()
                    - interval '61 seconds'

                WHERE namespace = %s
                """,
                (namespace,),
            )

            result = await reserve(
                conn,
                namespace,
                rpm=1,
            )

            assert result["admitted"] is True


# --------------------------------------------------
# 9. Previous quota day does not count
# --------------------------------------------------

async def test_previous_quota_day_is_excluded():

    namespace = make_test_namespace()

    async with await connect() as conn:

        async with conn.transaction(
            force_rollback=True
        ):

            await reserve(
                conn,
                namespace,
                rpd=1,
            )

            await conn.execute(
                """
                UPDATE public.ai_quota_attempts

                SET admitted_at =
                    clock_timestamp()
                    - interval '26 hours'

                WHERE namespace = %s
                """,
                (namespace,),
            )

            result = await reserve(
                conn,
                namespace,
                rpd=1,
            )

            assert result["admitted"] is True


# --------------------------------------------------
# 10. Shared model cooldown
# --------------------------------------------------

async def test_postgres_respects_cooldown():

    namespace = make_test_namespace()

    async with await connect() as conn:

        async with conn.transaction(
            force_rollback=True
        ):

            await reserve(
                conn,
                namespace,
            )

            await conn.execute(
                """
                UPDATE public.ai_quota_state

                SET cooldown_until =
                    clock_timestamp()
                    + interval '60 seconds'

                WHERE namespace = %s
                """,
                (namespace,),
            )

            result = await reserve(
                conn,
                namespace,
            )

            assert result["admitted"] is False
            assert result["reason"] == "cooldown"

            assert result["retry_after"] > 0


# --------------------------------------------------
# 11. Expired cooldown permits requests
# --------------------------------------------------

async def test_expired_cooldown_allows_requests():

    namespace = make_test_namespace()

    async with await connect() as conn:

        async with conn.transaction(
            force_rollback=True
        ):

            await reserve(
                conn,
                namespace,
            )

            await conn.execute(
                """
                UPDATE public.ai_quota_state

                SET cooldown_until =
                    clock_timestamp()
                    - interval '1 second'

                WHERE namespace = %s
                """,
                (namespace,),
            )

            result = await reserve(
                conn,
                namespace,
            )

            assert result["admitted"] is True


# --------------------------------------------------
# 12. Concurrent database connections
# --------------------------------------------------

async def test_atomic_concurrent_reservations():

    namespace = make_test_namespace()

    async def attempt():

        async with await connect() as conn:

            return await reserve(
                conn,
                namespace,
                rpm=2,
            )

    try:

        results = await asyncio.gather(
            *[attempt() for _ in range(6)],
            return_exceptions=True,
        )

        for result in results:
            assert not isinstance(
                result, BaseException
            ), result

        admitted = [
            result
            for result in results
            if result["admitted"]
        ]

        blocked = [
            result
            for result in results
            if not result["admitted"]
        ]

        assert len(admitted) == 2
        assert len(blocked) == 4

        assert all(
            result["reason"] == "rpm"
            for result in blocked
        )

    finally:

        # Concurrent reservations must commit to
        # verify visibility between connections.
        # Remove only this test's isolated records.

        async with await connect() as conn:

            async with conn.transaction():

                await conn.execute(
                    """
                    DELETE FROM public.ai_quota_attempts
                    WHERE namespace = %s
                    """,
                    (namespace,),
                )

                await conn.execute(
                    """
                    DELETE FROM public.ai_quota_state
                    WHERE namespace = %s
                    """,
                    (namespace,),
                )


# --------------------------------------------------
# 13. Persistent state across connections
# --------------------------------------------------

async def test_reservation_survives_reconnection():

    namespace = make_test_namespace()

    try:

        async with await connect() as first_conn:

            first = await reserve(
                first_conn,
                namespace,
                rpm=1,
            )

            assert first["admitted"] is True

        # A new connection must see the earlier
        # committed quota reservation.

        async with await connect() as second_conn:

            second = await reserve(
                second_conn,
                namespace,
                rpm=1,
            )

            assert second["admitted"] is False
            assert second["reason"] == "rpm"

    finally:

        async with await connect() as conn:

            async with conn.transaction():

                await conn.execute(
                    """
                    DELETE FROM public.ai_quota_attempts
                    WHERE namespace = %s
                    """,
                    (namespace,),
                )

                await conn.execute(
                    """
                    DELETE FROM public.ai_quota_state
                    WHERE namespace = %s
                    """,
                    (namespace,),
                )
