"""Read-only operational probes for the local portfolio demonstration."""

REQUIRED_TABLES = (
    "events",
    "tickets",
    "messages",
    "knowledge_base",
    "ai_quota_state",
    "ai_quota_attempts",
    "ai_quota_policy",
)
REQUIRED_SECTIONS = frozenset(
    {
        "brand-and-tone",
        "escalation-rules",
        "paddle-boards",
        "shelving",
        "returns-and-warranty",
        "shipping",
    }
)


class NotReady(RuntimeError):
    """A required local configuration or database dependency is not ready."""


def verify_readiness() -> None:
    """Check configuration and database access without Gmail or model requests."""
    from app import db
    from app.production_checks import validate_production_configuration

    validate_production_configuration()
    with db.connect() as conn, conn.transaction():
        conn.execute("SET TRANSACTION READ ONLY")
        tables = conn.execute(
            """SELECT name, to_regclass('public.' || name) IS NOT NULL AS present
               FROM unnest(%s::text[]) AS required(name)""",
            (list(REQUIRED_TABLES),),
        ).fetchall()
        if {row["name"] for row in tables if row["present"]} != set(REQUIRED_TABLES):
            raise NotReady("Required database table missing")
        # Probe the columns introduced by the delivery recovery migrations.
        conn.execute(
            """SELECT lease_expires_at, next_attempt_at, outbound_message_id,
                      outbound_gmail_id, labels_applied_at, delivery_review_closed_at
               FROM public.events LIMIT 0"""
        )
        sections = conn.execute(
            """SELECT DISTINCT section FROM public.knowledge_base
               WHERE btrim(content) <> ''"""
        ).fetchall()
        if not REQUIRED_SECTIONS <= {row["section"] for row in sections}:
            raise NotReady("Required knowledge section missing")


def operational_summary() -> dict:
    """Return aggregate database state only, never customer content or identifiers."""
    from app import db

    with db.connect() as conn, conn.transaction():
        conn.execute("SET TRANSACTION READ ONLY")
        counts = conn.execute(
            """SELECT
                 count(*) AS total,
                 count(*) FILTER (WHERE status = 'processing') AS processing,
                 count(*) FILTER (WHERE status = 'processed') AS processed,
                 count(*) FILTER (WHERE status = 'skipped') AS skipped,
                 count(*) FILTER (WHERE status = 'failed') AS failed,
                 count(*) FILTER (WHERE status = 'deferred') AS deferred,
                 count(*) FILTER (WHERE status = 'review') AS review,
                 count(*) FILTER (WHERE status = 'deferred'
                    AND next_attempt_at <= now()) AS due_deferred,
                 count(*) FILTER (WHERE status = 'processing'
                    AND (lease_expires_at IS NULL
                         OR lease_expires_at <= clock_timestamp())) AS expired_leases,
                 count(*) FILTER (WHERE status = 'review'
                    AND delivery_review_closed_at IS NULL) AS open_reviews,
                 count(*) FILTER (WHERE status = 'processed'
                    AND outbound_message_id IS NOT NULL
                    AND labels_applied_at IS NULL) AS pending_delivery_labels
               FROM public.events"""
        ).fetchone()
        tickets = conn.execute(
            """SELECT count(*) AS total,
                 count(*) FILTER (WHERE status = 'open') AS open,
                 count(*) FILTER (WHERE status = 'answered') AS answered,
                 count(*) FILTER (WHERE status = 'escalated') AS escalated
               FROM public.tickets"""
        ).fetchone()
    return {"events": dict(counts), "tickets": dict(tickets)}
