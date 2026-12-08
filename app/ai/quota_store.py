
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


class PostgresQuotaStore:
    """Shared PostgreSQL-backed quota reservations."""

    async def reserve(
        self,
        model_id: str,
        input_tokens: int,
    ) -> QuotaDecision:

        try:

            async with await psycopg.AsyncConnection.connect(
                settings.database_url,
                autocommit=True,
                row_factory=dict_row,
                connect_timeout=(
                    settings.ai_quota_db_timeout_seconds
                ),
            ) as conn:

                async with conn.transaction():

                    timeout_ms = (
                        settings.ai_quota_db_timeout_seconds
                        * 1000
                    )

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

                        raise QuotaStorageUnavailable(
                            "No quota decision returned"
                        )

                    return QuotaDecision(
                        admitted=row["admitted"],
                        reason=row["reason"],
                        retry_after=row["retry_after"],
                    )

        except psycopg.Error as error:

            # Do not expose the connection string
            # or full database exception body.

            raise QuotaStorageUnavailable(
                type(error).__name__
            ) from error


    async def set_cooldown(
        self,
        model_id: str,
        seconds: float,
    ) -> None:
        """Extend a shared model cooldown atomically."""

        import math

        if not math.isfinite(seconds) or seconds <= 0:

            raise ValueError(
                "Cooldown must be finite and positive"
            )

        try:

            async with await psycopg.AsyncConnection.connect(
                settings.database_url,
                autocommit=True,
                row_factory=dict_row,
                connect_timeout=(
                    settings.ai_quota_db_timeout_seconds
                ),
            ) as conn:

                async with conn.transaction():

                    await conn.execute(
                        """
                        SELECT set_config(
                            'statement_timeout',
                            %s,
                            true
                        )
                        """,
                        (
                            str(
                                settings.ai_quota_db_timeout_seconds
                                * 1000
                            ),
                        ),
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

            raise QuotaStorageUnavailable(
                type(error).__name__
            ) from error

