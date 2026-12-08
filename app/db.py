import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from uuid import uuid4

from app.config import settings

class LostEventClaim(RuntimeError):
    """The worker no longer owns this email event."""

def connect() -> psycopg.Connection:
    return psycopg.connect(settings.database_url, autocommit=True, row_factory=dict_row)





def start_event(
    gmail_message_id: str,
    max_attempts: int = 3,
) -> dict | None:
    """Atomically claim an eligible email with a durable lease."""

    if max_attempts < 1:
        raise ValueError("max_attempts must be positive")

    claim_token = uuid4()

    with connect() as conn:

        return conn.execute(
            """
            INSERT INTO events (
                gmail_message_id,
                claim_token,
                lease_expires_at
            )

            VALUES (
                %s,
                %s,
                clock_timestamp()
                + make_interval(secs => %s)
            )

            ON CONFLICT (gmail_message_id)

            DO UPDATE SET

                attempts = events.attempts + 1,

                status = 'processing',

                error = NULL,

                next_attempt_at = NULL,

                deferred_reason = NULL,

                review_reason = NULL,

                claim_token = EXCLUDED.claim_token,

                lease_expires_at =
                    clock_timestamp()
                    + make_interval(secs => %s)

            WHERE

                events.delivery_started_at IS NULL

                AND events.attempts < %s

                AND (

                    events.status = 'failed'

                    OR (

                        events.status = 'deferred'

                        AND events.next_attempt_at
                            <= clock_timestamp()

                    )

                )

            RETURNING
                id,
                attempts,
                deferral_count,
                claim_token,
                lease_expires_at
            """,
            (
                gmail_message_id,
                claim_token,
                settings.worker_lease_seconds,
                settings.worker_lease_seconds,
                max_attempts,
            ),
        ).fetchone()




def begin_delivery(
    gmail_message_id: str,
    claim_token,
) -> None:
    """Authorize delivery only for the current unexpired owner."""

    with connect() as conn:

        cursor = conn.execute(
            """
            UPDATE events

            SET delivery_started_at =
                clock_timestamp()

            WHERE gmail_message_id = %s

              AND claim_token = %s

              AND status = 'processing'

              AND lease_expires_at >
                  clock_timestamp()

              AND delivery_started_at IS NULL
            """,
            (
                gmail_message_id,
                claim_token,
            ),
        )

        if cursor.rowcount != 1:

            raise LostEventClaim(
                "Email delivery permission denied"
            )




def defer_event(
    event_id: int,
    reason: str,
    delay_seconds: int,
    claim_token,
) -> None:
    """Release ownership and schedule a technical retry."""

    if delay_seconds < 1:

        raise ValueError(
            "Deferral delay must be positive"
        )

    with connect() as conn:

        cursor = conn.execute(
            """
            UPDATE events

            SET

                status = 'deferred',

                deferred_reason = %s,

                next_attempt_at =
                    clock_timestamp()
                    + make_interval(secs => %s),

                deferral_count = deferral_count + 1,

                last_deferred_at = clock_timestamp(),

                attempts = GREATEST(
                    attempts - 1,
                    0
                ),

                error = NULL,

                claim_token = NULL,

                lease_expires_at = NULL

            WHERE id = %s

              AND status = 'processing'

              AND claim_token = %s

              AND lease_expires_at >
                  clock_timestamp()

              AND delivery_started_at IS NULL
            """,
            (
                reason,
                delay_seconds,
                event_id,
                claim_token,
            ),
        )

        if cursor.rowcount != 1:

            raise LostEventClaim(
                "Event deferral permission denied"
            )



def get_event_status(
    gmail_message_id: str,
) -> str | None:

    with connect() as conn:

        row = conn.execute(
            """
            SELECT status

            FROM events

            WHERE gmail_message_id = %s
            """,
            (gmail_message_id,),
        ).fetchone()

        if row is None:

            return None

        return row["status"]



def finish_event(
    event_id: int,
    status: str,
    result: dict,
    claim_token,
) -> None:
    """Complete an event only when the claim is still valid."""

    if status not in {"processed", "skipped"}:

        raise ValueError(
            "Invalid completion status"
        )

    with connect() as conn:

        cursor = conn.execute(
            """
            UPDATE events

            SET

                status = %s,

                result = %s,

                processed_at = clock_timestamp(),

                claim_token = NULL,

                lease_expires_at = NULL,

                next_attempt_at = NULL

            WHERE id = %s

              AND status = 'processing'

              AND claim_token = %s

              AND lease_expires_at >
                  clock_timestamp()
            """,
            (
                status,
                Jsonb(result),
                event_id,
                claim_token,
            ),
        )

        if cursor.rowcount != 1:

            raise LostEventClaim(
                "Event completion permission denied"
            )




def fail_event(
    event_id: int,
    error: str,
    claim_token,
    max_attempts: int = 3,
) -> None:
    """Record failures without permitting stale ownership."""

    if max_attempts < 1:

        raise ValueError(
            "max_attempts must be positive"
        )

    with connect() as conn:

        cursor = conn.execute(
            """
            UPDATE events

            SET

                status = CASE

                    WHEN delivery_started_at IS NOT NULL
                        THEN 'review'

                    WHEN attempts >= %s
                        THEN 'review'

                    ELSE 'failed'

                END,

                review_reason = CASE

                    WHEN delivery_started_at IS NOT NULL
                        THEN 'delivery-outcome-unknown'

                    WHEN attempts >= %s
                        THEN 'retry-budget-exhausted'

                    ELSE NULL

                END,

                error = %s,

                next_attempt_at = NULL,

                claim_token = NULL,

                lease_expires_at = NULL

            WHERE id = %s

              AND status = 'processing'

              AND claim_token = %s

              AND lease_expires_at >
                  clock_timestamp()
            """,
            (
                max_attempts,
                max_attempts,
                error,
                event_id,
                claim_token,
            ),
        )

        if cursor.rowcount != 1:

            raise LostEventClaim(
                "Event failure update permission denied"
            )


def upsert_ticket(gmail_thread_id: str, customer_email: str, subject: str) -> int:
    with connect() as conn:
        row = conn.execute(
            """
            insert into tickets (gmail_thread_id, customer_email, subject)
            values (%s, %s, %s)
            on conflict (gmail_thread_id) do update set updated_at = now()
            returning id
            """,
            (gmail_thread_id, customer_email, subject),
        ).fetchone()
        return row["id"]


def update_ticket(
    ticket_id: int, status: str, category: str | None = None, proposed_action: str | None = None
) -> None:
    with connect() as conn:
        conn.execute(
            """
            update tickets
            set status = %s, category = coalesce(%s, category),
                proposed_action = %s, updated_at = now()
            where id = %s
            """,
            (status, category, proposed_action, ticket_id),
        )


def save_message(
    ticket_id: int, gmail_message_id: str, direction: str, from_address: str, body: str
) -> None:
    with connect() as conn:
        conn.execute(
            """
            insert into messages (ticket_id, gmail_message_id, direction, from_address, body)
            values (%s, %s, %s, %s, %s)
            on conflict (gmail_message_id) do nothing
            """,
            (ticket_id, gmail_message_id, direction, from_address, body),
        )


def list_sections() -> list[str]:
    with connect() as conn:
        rows = conn.execute("select distinct section from knowledge_base order by section").fetchall()
        return [row["section"] for row in rows]


def get_section(section: str) -> list[dict]:
    with connect() as conn:
        return conn.execute(
            "select title, content from knowledge_base where section = %s order by id",
            (section,),
        ).fetchall()

def list_due_deferred_message_ids(
    limit: int = 100,
) -> list[str]:
    """Return deferred emails that are eligible for processing."""

    if limit < 1:
        raise ValueError("limit must be positive")

    with connect() as conn:
        rows = conn.execute(
            """
            SELECT gmail_message_id
            FROM events

            WHERE status = 'deferred'
              AND next_attempt_at <= now()

            ORDER BY next_attempt_at, id

            LIMIT %s
            """,
            (limit,),
        ).fetchall()

    return [
        row["gmail_message_id"]
        for row in rows
    ]


def recover_expired_events(
    max_attempts: int = 3,
    limit: int = 100,
) -> int:
    """Recover abandoned claims without blindly resending emails."""

    if max_attempts < 1 or limit < 1:

        raise ValueError(
            "Recovery limits must be positive"
        )

    with connect() as conn:

        cursor = conn.execute(
            """
            WITH expired AS (

                SELECT id

                FROM events

                WHERE status = 'processing'

                  AND (
                      lease_expires_at IS NULL
                      OR lease_expires_at
                          <= clock_timestamp()
                  )

                ORDER BY id

                LIMIT %s

                FOR UPDATE SKIP LOCKED

            )

            UPDATE events AS e

            SET

                status = CASE

                    WHEN e.delivery_started_at IS NOT NULL
                        THEN 'review'

                    WHEN e.attempts >= %s
                        THEN 'review'

                    ELSE 'failed'

                END,

                review_reason = CASE

                    WHEN e.delivery_started_at IS NOT NULL
                        THEN 'abandoned-delivery-unknown'

                    WHEN e.attempts >= %s
                        THEN 'retry-budget-exhausted'

                    ELSE NULL

                END,

                error = 'WorkerLeaseExpired',

                claim_token = NULL,

                lease_expires_at = NULL,

                next_attempt_at = NULL

            FROM expired

            WHERE e.id = expired.id
            """,
            (
                limit,
                max_attempts,
                max_attempts,
            ),
        )

        return cursor.rowcount


def list_retryable_failed_message_ids(
    limit: int = 100,
    max_attempts: int = 3,
) -> list[str]:
    """Discover safe failures independently of Gmail search."""

    if limit < 1 or max_attempts < 1:

        raise ValueError(
            "Retry limits must be positive"
        )

    with connect() as conn:

        rows = conn.execute(
            """
            SELECT gmail_message_id

            FROM events

            WHERE status = 'failed'

              AND delivery_started_at IS NULL

              AND attempts < %s

            ORDER BY created_at, id

            LIMIT %s
            """,
            (
                max_attempts,
                limit,
            ),
        ).fetchall()

    return [
        row["gmail_message_id"]
        for row in rows
    ]
