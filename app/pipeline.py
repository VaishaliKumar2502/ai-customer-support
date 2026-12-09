import logging
from email.utils import parseaddr
from uuid import uuid4

from app import db
from app.ai.deferral import build_deferral_plan
from app.ai.workflow import decide_with_deadline
from app.blocking_io import run_blocking
from app.gmail import (
    ESCALATED_LABEL,
    PROCESSED_LABEL,
    Gmail,
    format_thread,
    get_body,
    get_headers,
    has_attachments,
)
from app.guards import skip_reason

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 3


async def handle_message(
    gmail: Gmail,
    message_id: str,
) -> None:

    event = await run_blocking(
        db.start_event,
        message_id,
        max_attempts=MAX_ATTEMPTS,
    )

    if event is None:
        current_status = await run_blocking(db.get_event_status, message_id)

        if current_status in {
            "processed",
            "skipped",
        }:
            result = await run_blocking(db.get_pending_delivery_result, message_id)
            await run_blocking(repair_delivery_labels, gmail, message_id, result)

        return

    event_id = event["id"]

    claim_token = event["claim_token"]

    try:
        status, result = await process(
            gmail,
            message_id,
            claim_token,
        )

    except db.ThreadDeliveryPending:
        try:
            await run_blocking(
                db.defer_event,
                event_id,
                reason="thread-delivery-pending",
                delay_seconds=300,
                claim_token=claim_token,
            )
        except db.LostEventClaim:
            logger.warning("email_claim_lost event_id=%s", event_id)
        return

    except db.LostEventClaim:
        logger.warning(
            "email_claim_lost event_id=%s",
            event_id,
        )

        # Never modify an event we no longer own.
        return

    except Exception as error:
        plan = build_deferral_plan(error)

        try:
            if plan is not None:
                await run_blocking(
                    db.defer_event,
                    event_id,
                    reason=plan.reason,
                    delay_seconds=plan.delay_seconds,
                    claim_token=claim_token,
                )

                return

            await run_blocking(
                db.fail_event,
                event_id,
                type(error).__name__,
                claim_token=claim_token,
                max_attempts=MAX_ATTEMPTS,
            )

        except db.LostEventClaim:
            logger.warning(
                "email_claim_lost event_id=%s",
                event_id,
            )

            return

        raise

    # Delivered events were already completed atomically with their receipt.
    # Skipped events have no external send and use the original completion path.
    if status == "skipped":
        try:
            await run_blocking(
                db.finish_event, event_id, status, result, claim_token=claim_token
            )
        except db.LostEventClaim:
            logger.warning("email_completion_claim_lost event_id=%s", event_id)
            return
    await run_blocking(
        repair_delivery_labels,
        gmail,
        message_id,
        result if status == "processed" else None,
    )


def repair_delivery_labels(
    gmail: Gmail, message_id: str, decision: dict | None
) -> None:
    """Apply escalation first; completion is durable even if label writes fail."""
    if decision is not None and decision.get("action") == "escalate":
        gmail.add_label(message_id, ESCALATED_LABEL)
    gmail.add_label(message_id, PROCESSED_LABEL)
    if decision is not None:
        db.mark_delivery_labels_applied(message_id)


async def process(
    gmail: Gmail,
    message_id: str,
    claim_token,
) -> tuple[str, dict]:
    message = await run_blocking(gmail.get_message, message_id)
    headers = get_headers(message)

    reason = skip_reason(message, headers, gmail.address)
    if reason:
        return "skipped", {"reason": reason}

    sender = parseaddr(headers.get("from", ""))[1]
    ticket_id = await run_blocking(
        db.upsert_ticket, message["threadId"], sender, headers.get("subject", "")
    )
    await run_blocking(
        db.save_message, ticket_id, message_id, "in", sender, get_body(message)
    )

    thread = await run_blocking(gmail.get_thread, message["threadId"])
    if await run_blocking(gmail.is_escalated, thread):
        # A colleague owns this thread until they remove the needs-human label.
        return "skipped", {"reason": "thread is escalated"}

    decision = await decide_with_deadline(
        format_thread(thread, gmail.address, through_message_id=message_id),
        has_attachments(message),
    )

    # Construct the MIME message before authorizing the irreversible side effect.
    outbound_message_id = f"<ai-{uuid4().hex}@{gmail.address.rsplit('@', 1)[1]}>"
    result = decision.model_dump()
    payload = await run_blocking(
        gmail.prepare_reply,
        message,
        decision.reply,
        outbound_message_id=outbound_message_id,
    )
    await run_blocking(
        db.prepare_delivery,
        message_id,
        claim_token,
        ticket_id=ticket_id,
        outbound_message_id=outbound_message_id,
        sender=gmail.address,
        decision=result,
    )
    sent = await run_blocking(gmail.send_prepared_reply, payload)
    if sent.get("threadId") != message["threadId"]:
        raise ValueError("Gmail receipt has unexpected thread identity")
    await run_blocking(
        db.confirm_delivery,
        message_id,
        outbound_message_id,
        sent["id"],
        claim_token=claim_token,
    )
    return "processed", result
