import logging

from app.ai.agent import write_reply
from app.ai.answer_plan import SupportOutcome
from app.ai.classifier import classify
from app.ai.resilience import AIServiceUnavailable
from app.ai.rules import CUSTOMER_STEPS, resolve_issue
from app.ai.schemas import Decision
from app.ai.security import acknowledgement, input_violation, reply_violation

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
            "technical_escalation stage=classification error=%s",
            error,
        )

        return Decision(
            action="escalate",
            section="other",
            reply=SERVICE_UNAVAILABLE_REPLY,
            reason=f"Technical AI failure: {error}",
            proposed_action=None,
            reason_code="technical_failure",
        )

    # Preserve the category, but never send model-generated handoff text.
    def escalate(
        reason: str,
        proposed_action: str | None = None,
        *,
        code: str = "business_rule",
    ) -> Decision:

        logger.info(
            "ai_decision action=escalate section=%s reason_code=%s",
            classification.section,
            code,
        )
        return Decision(
            action="escalate",
            section=classification.section,
            reply=acknowledgement(thread, classification.language),
            reason=reason,
            proposed_action=proposed_action,
            reason_code=code,
        )

    # --------------------------------------------------
    # Stage 2: Mandatory escalation rules
    # --------------------------------------------------

    if has_attachments:
        return escalate("The email has attachments", code="attachment")

    if violation := input_violation(thread):
        logger.warning("ai_security_block stage=input reason_code=%s", violation)
        return escalate("Suspicious customer instruction", code=violation)

    if classification.needs_human:
        return escalate(classification.reason, code="classifier_escalation")

    # --------------------------------------------------
    # Stage 3: Knowledge-based support agent
    # --------------------------------------------------

    try:
        answer = await write_reply(
            thread,
            classification.section,
            language=classification.language,
        )

    except AIServiceUnavailable as error:
        logger.error(
            "technical_escalation stage=support_reply section=%s error=%s",
            classification.section,
            error,
        )

        return escalate(f"Technical AI failure: {error}", code="technical_failure")

    # --------------------------------------------------
    # Stage 4: Agent-level safety checks
    # --------------------------------------------------

    if answer.action == "escalate":
        if isinstance(answer, SupportOutcome):
            # Only application-created outcomes can carry an approved internal step.
            if answer.approved_step is not None:
                if (
                    answer.issue is None
                    or answer.approved_step in CUSTOMER_STEPS
                    or resolve_issue(answer.issue) != answer.approved_step
                ):
                    return escalate(
                        "Invalid approved step", code="approved_step_mismatch"
                    )
                return escalate(
                    f"Next step: {answer.approved_step}",
                    proposed_action=answer.approved_step,
                )
            return escalate(answer.reasoning, code=answer.reason_code)
        return escalate(answer.reasoning, code="agent_escalation")

    if not answer.enough_information:
        return escalate(
            "The knowledge base does not answer this", code="insufficient_knowledge"
        )

    # --------------------------------------------------
    # Stage 5: Deterministic business rules
    # --------------------------------------------------

    if answer.issue:
        step = resolve_issue(answer.issue)
        if isinstance(answer, SupportOutcome) and answer.approved_step != step:
            return escalate("Invalid approved step", code="approved_step_mismatch")

        if step not in CUSTOMER_STEPS:
            return escalate(
                f"Next step: {step}",
                proposed_action=step,
            )

    if answer.promises_an_action:
        return escalate("The reply promises an action", code="model_commitment")

    if violation := reply_violation(answer.reply):
        logger.warning("ai_security_block stage=reply reason_code=%s", violation)
        return escalate("Reply failed policy check", code=violation)

    # --------------------------------------------------
    # Stage 6: Approved automated reply
    # --------------------------------------------------

    code = (
        "approved_policy_answer"
        if isinstance(answer, SupportOutcome)
        and answer.reason_code == "approved_policy_answer"
        else "approved"
    )
    logger.info(
        "ai_decision action=reply section=%s reason_code=%s",
        classification.section,
        code,
    )
    return Decision(
        action="reply",
        section=classification.section,
        reply=answer.reply,
        reason=answer.reasoning,
        reason_code=code,
    )
