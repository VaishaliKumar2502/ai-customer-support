import asyncio
import math
from dataclasses import dataclass

import psycopg
from psycopg.rows import dict_row

from app.config import settings


@dataclass(frozen=True)
class QuotaDecision:
    admitted: bool
    reason: str
    retry_after: float | None


class QuotaStorageUnavailable(RuntimeError):
    """Persistent quota storage could not be accessed."""

    def __init__(self, message: str, *, reason: str = "quota-storage-unavailable"):
        self.reason = reason
        super().__init__(message)


class PostgresQuotaStore:
    """Shared PostgreSQL-backed quota reservations."""

    async def _ensure_policy(self, conn: psycopg.AsyncConnection) -> None:
        """Reject workers with conflicting budgets in the same namespace."""
        policy = (
            settings.ai_requests_per_minute,
            settings.ai_tokens_per_minute,
            settings.ai_requests_per_day,
            settings.ai_rate_limit_window_seconds,
            settings.ai_quota_retention_days,
        )
        if policy[-1] < 3 or policy[-1] * 86400 <= policy[-2]:
            raise QuotaStorageUnavailable("Unsafe quota retention configuration")
        await conn.execute(
            """
            INSERT INTO public.ai_quota_policy (
                namespace, requests_per_minute, tokens_per_minute,
                requests_per_day, window_seconds, retention_days
            ) VALUES (%s, %s, %s, %s, %s, %s)
            ON CONFLICT (namespace) DO NOTHING
            """,
            (settings.ai_quota_namespace, *policy),
        )
        cursor = await conn.execute(
            """
            SELECT requests_per_minute, tokens_per_minute, requests_per_day,
                   window_seconds, retention_days
            FROM public.ai_quota_policy WHERE namespace = %s FOR SHARE
            """,
            (settings.ai_quota_namespace,),
        )
        row = await cursor.fetchone()
        if row is None or tuple(row.values()) != policy:
            raise QuotaStorageUnavailable("Conflicting shared quota policy")

    async def reserve(
        self,
        model_id: str,
        input_tokens: int,
    ) -> QuotaDecision:
        """Bound the complete reservation, including connect and commit."""
        try:
            async with asyncio.timeout(settings.ai_quota_db_timeout_seconds):
                return await self._reserve(model_id, input_tokens)
        except TimeoutError as error:
            # Commit may have succeeded before the timeout. Never refund or
            # retry this reservation here, and never call the provider.
            raise QuotaStorageUnavailable(
                "Quota reservation timed out", reason="quota-storage-timeout"
            ) from error

    async def _reserve(self, model_id: str, input_tokens: int) -> QuotaDecision:
        try:
            async with (
                await psycopg.AsyncConnection.connect(
                    settings.database_url,
                    autocommit=True,
                    row_factory=dict_row,
                    connect_timeout=(settings.ai_quota_db_timeout_seconds),
                ) as conn,
                conn.transaction(),
            ):
                timeout_ms = settings.ai_quota_db_timeout_seconds * 1000

                await conn.execute(
                    """
                        SELECT set_config(
                            'statement_timeout',
                            %s,
                            true
                        )
                        """,
                    (str(timeout_ms),),
                )

                await self._ensure_policy(conn)

                cursor = await conn.execute(
                    """
                        SELECT *
                        FROM public.reserve_ai_quota(
                            %s, %s, %s, %s, %s, %s, %s
                        )
                        """,
                    (
                        settings.ai_quota_namespace,
                        model_id,
                        input_tokens,
                        settings.ai_requests_per_minute,
                        settings.ai_tokens_per_minute,
                        settings.ai_requests_per_day,
                        settings.ai_rate_limit_window_seconds,
                    ),
                )

                row = await cursor.fetchone()

                if row is None:
                    raise QuotaStorageUnavailable("No quota decision returned")

                return QuotaDecision(
                    admitted=row["admitted"],
                    reason=row["reason"],
                    retry_after=row["retry_after"],
                )

        except psycopg.Error as error:
            # Do not expose the connection string
            # or full database exception body.

            raise QuotaStorageUnavailable(type(error).__name__) from error

    async def set_cooldown(
        self,
        model_id: str,
        seconds: float,
    ) -> None:
        """Extend a shared model cooldown atomically."""

        if not math.isfinite(seconds) or seconds <= 0:
            raise ValueError("Cooldown must be finite and positive")

        try:
            async with asyncio.timeout(settings.ai_quota_db_timeout_seconds):
                await self._persist_cooldown(model_id, seconds)
        except TimeoutError as error:
            raise QuotaStorageUnavailable("Cooldown persistence timed out") from error

    async def _persist_cooldown(self, model_id: str, seconds: float) -> None:
        try:
            async with (
                await psycopg.AsyncConnection.connect(
                    settings.database_url,
                    autocommit=True,
                    row_factory=dict_row,
                    connect_timeout=(settings.ai_quota_db_timeout_seconds),
                ) as conn,
                conn.transaction(),
            ):
                await conn.execute(
                    """
                        SELECT set_config(
                            'statement_timeout',
                            %s,
                            true
                        )
                        """,
                    (str(settings.ai_quota_db_timeout_seconds * 1000),),
                )

                await conn.execute(
                    """
                        INSERT INTO public.ai_quota_state AS s (
                            namespace,
                            model_id,
                            cooldown_until
                        )

                        VALUES (
                            %s,
                            %s,
                            clock_timestamp()
                            + make_interval(secs => %s)
                        )

                        ON CONFLICT (
                            namespace,
                            model_id
                        )

                        DO UPDATE SET

                            cooldown_until = GREATEST(

                                s.cooldown_until,

                                EXCLUDED.cooldown_until

                            )
                        """,
                    (
                        settings.ai_quota_namespace,
                        model_id,
                        seconds,
                    ),
                )

        except psycopg.Error as error:
            raise QuotaStorageUnavailable(type(error).__name__) from error

    async def cleanup_expired_attempts(self) -> int:
        """Delete only old attempts in this namespace; keep shared cooldowns."""
        try:
            async with (
                asyncio.timeout(settings.ai_quota_db_timeout_seconds),
                await psycopg.AsyncConnection.connect(
                    settings.database_url,
                    autocommit=True,
                    row_factory=dict_row,
                    connect_timeout=settings.ai_quota_db_timeout_seconds,
                ) as conn,
                conn.transaction(),
            ):
                await conn.execute(
                    "SELECT set_config('statement_timeout', %s, true)",
                    (str(settings.ai_quota_db_timeout_seconds * 1000),),
                )
                await self._ensure_policy(conn)
                cursor = await conn.execute(
                    """
                    DELETE FROM public.ai_quota_attempts
                    WHERE namespace = %s
                      AND admitted_at < clock_timestamp()
                          - make_interval(secs => %s)
                    """,
                    (
                        settings.ai_quota_namespace,
                        settings.ai_quota_retention_days * 86400,
                    ),
                )
                return cursor.rowcount
        except (psycopg.Error, TimeoutError) as error:
            raise QuotaStorageUnavailable(type(error).__name__) from error
