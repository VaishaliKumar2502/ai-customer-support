
import logging

from app.ai.agent import write_reply
from app.ai.classifier import classify
from app.ai.resilience import AIServiceUnavailable
from app.ai.rules import CUSTOMER_STEPS, resolve_issue
from app.ai.schemas import Decision


logger = logging.getLogger(__name__)


# Used only when classification itself cannot complete.
# This message does not require an AI model.
SERVICE_UNAVAILABLE_REPLY = (
    "Hello,\n\n"
    "Thank you for your message. "
    "A colleague will review your request.\n\n"
    "Harbor & Pine support"
)


async def decide(
    thread: str,
    has_attachments: bool = False,
) -> Decision:
    """Run the asynchronous AI workflow and enforce business rules."""

    # --------------------------------------------------
    # Stage 1: Classification
    # --------------------------------------------------

    try:

        classification = await classify(thread)

    except AIServiceUnavailable as error:

        logger.error(
            "technical_escalation "
            "stage=classification error=%s",
            error,
        )

        return Decision(
            action="escalate",
            section="other",
            reply=SERVICE_UNAVAILABLE_REPLY,
            reason=f"Technical AI failure: {error}",
            proposed_action=None,
        )

    # Preserve the detected category and acknowledgement.
    def escalate(
        reason: str,
        proposed_action: str | None = None,
    ) -> Decision:

        return Decision(
            action="escalate",
            section=classification.section,
            reply=classification.acknowledgement,
            reason=reason,
            proposed_action=proposed_action,
        )

    # --------------------------------------------------
    # Stage 2: Mandatory escalation rules
    # --------------------------------------------------

    if has_attachments:

        return escalate(
            "The email has attachments"
        )

    if classification.needs_human:

        return escalate(
            classification.reason
        )

    # --------------------------------------------------
    # Stage 3: Knowledge-based support agent
    # --------------------------------------------------

    try:

        answer = await write_reply(
            thread,
            classification.section,
        )

    except AIServiceUnavailable as error:

        logger.error(
            "technical_escalation "
            "stage=support_reply section=%s error=%s",
            classification.section,
            error,
        )

        return escalate(
            f"Technical AI failure: {error}"
        )

    # --------------------------------------------------
    # Stage 4: Agent-level safety checks
    # --------------------------------------------------

    if answer.action == "escalate":

        return escalate(
            answer.reasoning
        )

    if not answer.enough_information:

        return escalate(
            "The knowledge base does not answer this"
        )

    # --------------------------------------------------
    # Stage 5: Deterministic business rules
    # --------------------------------------------------

    if answer.issue:

        step = resolve_issue(answer.issue)

        if step not in CUSTOMER_STEPS:

            return escalate(
                f"Next step: {step}",
                proposed_action=step,
            )

    if answer.promises_an_action:

        return escalate(
            "The reply promises an action"
        )

    # --------------------------------------------------
    # Stage 6: Approved automated reply
    # --------------------------------------------------

    return Decision(
        action="reply",
        section=classification.section,
        reply=answer.reply,
        reason=answer.reasoning,
    )
