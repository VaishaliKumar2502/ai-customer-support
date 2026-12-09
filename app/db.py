from urllib.parse import urlsplit
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.config import settings


class LostEventClaim(RuntimeError):
    """The worker no longer owns this email event."""


def connect() -> psycopg.Connection:
    # Session settings are not guaranteed to persist through a transaction pooler.
    # Supabase documents session-level timeouts for direct/session connections.
    target = urlsplit(settings.database_url)
    host = target.hostname or ""
    if target.port == 6543 and host.endswith((".pooler.supabase.com", ".supabase.co")):
        raise ValueError("Use a Supabase direct or session-pooler database connection")
    conn = psycopg.connect(
        settings.database_url,
        autocommit=True,
        row_factory=dict_row,
        connect_timeout=settings.db_connect_timeout_seconds,
    )
    try:
        conn.execute(
            """SELECT set_config('statement_timeout', %s, false),
                      set_config('lock_timeout', %s, false)""",
            (
                str(settings.db_statement_timeout_seconds * 1000),
                str(settings.db_lock_timeout_seconds * 1000),
            ),
        )
    except BaseException:
        # Close a connection that could not be initialized, including on shutdown.
        conn.close()
        raise
    return conn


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
            raise LostEventClaim("Email delivery permission denied")


def defer_event(
    event_id: int,
    reason: str,
    delay_seconds: int,
    claim_token,
) -> None:
    """Release ownership and schedule a technical retry."""

    if delay_seconds < 1:
        raise ValueError("Deferral delay must be positive")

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
            raise LostEventClaim("Event deferral permission denied")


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
        raise ValueError("Invalid completion status")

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
              AND outbound_message_id IS NULL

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
            raise LostEventClaim("Event completion permission denied")


def fail_event(
    event_id: int,
    error: str,
    claim_token,
    max_attempts: int = 3,
) -> None:
    """Record failures without permitting stale ownership."""

    if max_attempts < 1:
        raise ValueError("max_attempts must be positive")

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
            raise LostEventClaim("Event failure update permission denied")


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
    ticket_id: int,
    status: str,
    category: str | None = None,
    proposed_action: str | None = None,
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
        rows = conn.execute(
            "select distinct section from knowledge_base order by section"
        ).fetchall()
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

    return [row["gmail_message_id"] for row in rows]


def recover_expired_events(
    max_attempts: int = 3,
    limit: int = 100,
) -> int:
    """Recover abandoned claims without blindly resending emails."""

    if max_attempts < 1 or limit < 1:
        raise ValueError("Recovery limits must be positive")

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
        raise ValueError("Retry limits must be positive")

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

    return [row["gmail_message_id"] for row in rows]


class ThreadDeliveryPending(RuntimeError):
    """A different event on this ticket has unresolved delivery or labels."""


def prepare_delivery(
    gmail_message_id: str,
    claim_token,
    *,
    ticket_id: int,
    outbound_message_id: str,
    sender: str,
    decision: dict,
) -> None:
    """Commit the approved payload and authorize one send under the current lease."""
    if not outbound_message_id or not sender or not decision.get("reply", "").strip():
        raise ValueError("Incomplete delivery payload")
    if decision.get("action") not in {"reply", "escalate"}:
        raise ValueError("Invalid delivery action")
    with connect() as conn, conn.transaction():
        event = conn.execute(
            """SELECT id FROM events WHERE gmail_message_id = %s
               AND claim_token = %s AND status = 'processing'
               AND lease_expires_at > clock_timestamp()
               AND delivery_started_at IS NULL FOR UPDATE""",
            (gmail_message_id, claim_token),
        ).fetchone()
        if event is None:
            raise LostEventClaim("Email delivery permission denied")
        ticket = conn.execute(
            "SELECT id FROM tickets WHERE id = %s FOR UPDATE", (ticket_id,)
        ).fetchone()
        if ticket is None:
            raise ValueError("Delivery ticket does not exist")
        # Serialize authorization per ticket. Uncertain sends and unapplied
        # labels must be resolved before another automatic reply on this ticket.
        pending = conn.execute(
            """SELECT 1 FROM events WHERE delivery_ticket_id = %s
               AND id <> %s AND outbound_message_id IS NOT NULL
               AND labels_applied_at IS NULL AND delivery_review_closed_at IS NULL LIMIT 1""",
            (ticket_id, event["id"]),
        ).fetchone()
        if pending is not None:
            raise ThreadDeliveryPending("Earlier delivery or labels unresolved")
        cursor = conn.execute(
            """UPDATE events SET delivery_started_at = clock_timestamp(),
                   delivery_ticket_id = %s, outbound_message_id = %s,
                   delivery_sender = %s, delivery_decision = %s
               WHERE id = %s AND claim_token = %s AND status = 'processing'
                   AND lease_expires_at > clock_timestamp()
                   AND delivery_started_at IS NULL""",
            (
                ticket_id,
                outbound_message_id,
                sender,
                Jsonb(decision),
                event["id"],
                claim_token,
            ),
        )
        if cursor.rowcount != 1:
            raise LostEventClaim("Email delivery permission denied")


def confirm_delivery(
    gmail_message_id: str,
    outbound_message_id: str,
    sent_id: str,
    *,
    claim_token=None,
) -> bool:
    """Atomically finalize a confirmed send; review recovery cannot authorize a send."""
    if (
        not isinstance(sent_id, str)
        or not sent_id.strip()
        or sent_id == gmail_message_id
    ):
        raise ValueError("Invalid Gmail delivery receipt")
    with connect() as conn, conn.transaction():
        row = conn.execute(
            """UPDATE events SET status = 'processed', result = delivery_decision,
                   outbound_gmail_id = %s, delivery_confirmed_at = clock_timestamp(),
                   processed_at = clock_timestamp(), claim_token = NULL,
                   lease_expires_at = NULL, error = NULL, review_reason = NULL,
                   next_attempt_at = NULL, reconcile_after = NULL,
                   label_retry_after = NULL
               WHERE gmail_message_id = %s AND outbound_message_id = %s
                   AND delivery_started_at IS NOT NULL AND outbound_gmail_id IS NULL
                   AND delivery_review_closed_at IS NULL
                   AND ((%s::uuid IS NOT NULL AND status = 'processing'
                         AND claim_token = %s AND lease_expires_at > clock_timestamp())
                        OR (%s::uuid IS NULL AND status = 'review'
                            AND review_reason IN ('delivery-outcome-unknown',
                                                  'abandoned-delivery-unknown')))
               RETURNING id, delivery_ticket_id, delivery_sender, delivery_decision""",
            (
                sent_id,
                gmail_message_id,
                outbound_message_id,
                claim_token,
                claim_token,
                claim_token,
            ),
        ).fetchone()
        if row is None:
            if claim_token is not None:
                raise LostEventClaim("Delivery completion permission denied")
            return False
        decision = row["delivery_decision"]
        ticket_id = row["delivery_ticket_id"]
        # No conflict suppression: a receipt collision must roll back completion.
        conn.execute(
            """INSERT INTO messages (ticket_id, gmail_message_id, direction, from_address, body)
               VALUES (%s, %s, 'out', %s, %s)""",
            (ticket_id, sent_id, row["delivery_sender"], decision["reply"]),
        )
        # The event id is registration order, not Gmail arrival order. Do not
        # let late reconciliation overwrite a later finalized event's ticket.
        conn.execute(
            """UPDATE tickets SET status = %s, category = %s, proposed_action = %s,
                   updated_at = clock_timestamp(), last_delivery_event_id = %s
               WHERE id = %s AND (last_delivery_event_id IS NULL OR last_delivery_event_id < %s)""",
            (
                "escalated" if decision["action"] == "escalate" else "answered",
                decision.get("section"),
                decision.get("proposed_action"),
                row["id"],
                ticket_id,
                row["id"],
            ),
        )
        return True


def get_pending_delivery_result(gmail_message_id: str) -> dict | None:
    with connect() as conn:
        row = conn.execute(
            """SELECT result FROM events WHERE gmail_message_id = %s
               AND status = 'processed' AND outbound_message_id IS NOT NULL
               AND labels_applied_at IS NULL""",
            (gmail_message_id,),
        ).fetchone()
        return row["result"] if row else None


def mark_delivery_labels_applied(gmail_message_id: str) -> None:
    with connect() as conn:
        conn.execute(
            """UPDATE events SET labels_applied_at = clock_timestamp(), label_retry_after = NULL
               WHERE gmail_message_id = %s AND status = 'processed'
                   AND outbound_message_id IS NOT NULL AND labels_applied_at IS NULL""",
            (gmail_message_id,),
        )


def take_due_delivery_reviews(limit: int = 10) -> list[dict]:
    """Schedule bounded, read-only recovery work; unresolved sends stay in review."""
    if not 1 <= limit <= 100:
        raise ValueError("Invalid recovery batch size")
    with connect() as conn:
        return conn.execute(
            """WITH due AS (
                   SELECT id FROM events WHERE status = 'review'
                     AND review_reason IN ('delivery-outcome-unknown', 'abandoned-delivery-unknown')
                     AND outbound_message_id IS NOT NULL
                     AND delivery_review_closed_at IS NULL
                     AND (reconcile_after IS NULL OR reconcile_after <= clock_timestamp())
                   ORDER BY reconcile_after NULLS FIRST, id LIMIT %s FOR UPDATE SKIP LOCKED
               )
               UPDATE events e SET reconcile_after = clock_timestamp() + interval '5 minutes'
               FROM due, tickets t WHERE e.id = due.id AND t.id = e.delivery_ticket_id
               RETURNING e.gmail_message_id, e.outbound_message_id, e.delivery_sender,
                         e.delivery_decision, t.gmail_thread_id""",
            (limit,),
        ).fetchall()


def take_due_delivery_labels(limit: int = 10) -> list[dict]:
    """Repair labels even if an incoming email is no longer in the inbox."""
    if not 1 <= limit <= 100:
        raise ValueError("Invalid label batch size")
    with connect() as conn:
        return conn.execute(
            """WITH due AS (
                   SELECT id FROM events WHERE status = 'processed'
                     AND outbound_message_id IS NOT NULL AND labels_applied_at IS NULL
                     AND (label_retry_after IS NULL OR label_retry_after <= clock_timestamp())
                   ORDER BY label_retry_after NULLS FIRST, id LIMIT %s FOR UPDATE SKIP LOCKED
               )
               UPDATE events e SET label_retry_after = clock_timestamp() + interval '5 minutes'
               FROM due WHERE e.id = due.id RETURNING e.gmail_message_id, e.result""",
            (limit,),
        ).fetchall()


def close_delivery_review(gmail_message_id: str, note: str) -> bool:
    """Record manual handling without asserting delivery or enabling an automated resend.

    Operators must stop all pollers and independently resolve the customer's case first.
    """
    note = note.strip()
    if not note or len(note) > 500:
        raise ValueError(
            "A non-empty review note of at most 500 characters is required"
        )
    with connect() as conn:
        cursor = conn.execute(
            """UPDATE events SET delivery_review_closed_at = clock_timestamp(),
                   delivery_review_note = %s, reconcile_after = NULL
               WHERE gmail_message_id = %s AND status = 'review'
                   AND review_reason IN ('delivery-outcome-unknown', 'abandoned-delivery-unknown',
                                         'legacy-delivery-outcome-unknown')
                   AND delivery_review_closed_at IS NULL""",
            (note, gmail_message_id),
        )
        return cursor.rowcount == 1
