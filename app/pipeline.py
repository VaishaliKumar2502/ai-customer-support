import logging
from email.utils import parseaddr

from app import db
from app.ai.deferral import build_deferral_plan
from app.ai.workflow import decide_with_deadline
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

    event = db.start_event(
        message_id,
        max_attempts=MAX_ATTEMPTS,
    )

    if event is None:
        current_status = db.get_event_status(message_id)

        if current_status in {
            "processed",
            "skipped",
        }:
            gmail.add_label(
                message_id,
                PROCESSED_LABEL,
            )

        return

    event_id = event["id"]

    claim_token = event["claim_token"]

    try:
        status, result = await process(
            gmail,
            message_id,
            claim_token,
        )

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
                db.defer_event(
                    event_id,
                    reason=plan.reason,
                    delay_seconds=plan.delay_seconds,
                    claim_token=claim_token,
                )

                return

            db.fail_event(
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

    try:
        db.finish_event(
            event_id,
            status,
            result,
            claim_token=claim_token,
        )

    except db.LostEventClaim:
        logger.warning(
            "email_completion_claim_lost event_id=%s",
            event_id,
        )

        return

    gmail.add_label(
        message_id,
        PROCESSED_LABEL,
    )


async def process(
    gmail: Gmail,
    message_id: str,
    claim_token,
) -> tuple[str, dict]:
    message = gmail.get_message(message_id)
    headers = get_headers(message)

    reason = skip_reason(message, headers, gmail.address)
    if reason:
        return "skipped", {"reason": reason}

    sender = parseaddr(headers.get("from", ""))[1]
    ticket_id = db.upsert_ticket(
        message["threadId"], sender, headers.get("subject", "")
    )
    db.save_message(ticket_id, message_id, "in", sender, get_body(message))

    thread = gmail.get_thread(message["threadId"])
    if gmail.is_escalated(thread):
        # A colleague owns this thread until they remove the needs-human label.
        return "skipped", {"reason": "thread is escalated"}

    decision = await decide_with_deadline(
        format_thread(thread, gmail.address, through_message_id=message_id),
        has_attachments(message),
    )

    # Persist delivery intent before the external side effect.
    db.begin_delivery(
        message_id,
        claim_token,
    )

    sent = gmail.send_reply(
        message,
        decision.reply,
    )
    db.save_message(ticket_id, sent["id"], "out", gmail.address, decision.reply)
    if decision.action == "escalate":
        gmail.add_label(message_id, ESCALATED_LABEL)
        db.update_ticket(
            ticket_id, "escalated", decision.section, decision.proposed_action
        )
    else:
        db.update_ticket(ticket_id, "answered", decision.section)
    return "processed", decision.model_dump()
