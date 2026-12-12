"""Pure answer contracts: structural checks, not a semantic truth verifier."""

import re
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, Field

from app.ai.policy_records import policy_records
from app.ai.rules import CUSTOMER_STEPS, resolve_issue
from app.ai.schemas import AgentReply, Issue
from app.ai.security import SIGN_OFF, reply_violation

GLOBAL_SECTIONS = ("brand-and-tone", "escalation-rules")
POLICY_SECTIONS = (
    *GLOBAL_SECTIONS,
    "paddle-boards",
    "shelving",
    "returns-and-warranty",
    "shipping",
    "other",
)

# These describe the existing formatted thread, not authenticated identities.
_ROLE = re.compile(
    r"^(Customer|Harbor & Pine support) \([^\r\n]*\):[ \t]*\n", re.MULTILINE
)
_ORDER = re.compile(
    r"\border(?:\s+(?:number|id))?\s*[:#]?\s*(\d{3}-\d{7}-\d{7})\b", re.IGNORECASE
)


def customer_text(thread: str) -> str:
    """Do not recover customer facts from a prior support message."""
    matches = list(_ROLE.finditer(thread))
    if not matches:
        return thread
    return "\n\n".join(
        thread[
            match.end() : matches[i + 1].start()
            if i + 1 < len(matches)
            else len(thread)
        ]
        for i, match in enumerate(matches)
        if match.group(1) == "Customer"
    )


class PolicyRequirement(BaseModel):
    instruction: str = Field(
        description="One decision-critical item the reply must communicate"
    )
    policy_id: str = Field(
        description="Copy the application-assigned policy_id from the supplied catalog"
    )


class IssueEvidence(BaseModel):
    field: Literal["problem", "days_since_delivery", "valve_checked", "part_numbers"]
    quote: str = Field(
        description="Verbatim customer text supporting the extracted field"
    )


class AnswerPlan(BaseModel):
    action: Literal["continue", "escalate"]
    intent: Literal["information", "product_issue", "unsupported"]
    reason: Literal[
        "supported", "policy_escalation", "insufficient_knowledge", "uncertain"
    ]
    known_facts: list[str] = Field(
        description="Verbatim excerpts of explicitly supplied customer facts"
    )
    missing_facts: list[str] = Field(
        description="Decision-critical unknown facts; never guess their values"
    )
    requirements: list[PolicyRequirement] = Field(
        description="Material facts, conditions, steps and follow-up required in the reply"
    )
    issue: Issue | None = None
    issue_evidence: list[IssueEvidence] = Field(default_factory=list)


class AnswerBlock(BaseModel):
    requirement_ids: list[int] = Field(
        description="IDs of the numbered requirements communicated by this block"
    )
    text: str = Field(description="Customer-facing body text, written only once")


class ComposedReply(BaseModel):
    action: Literal["reply", "escalate"]
    approved_step: str = Field(
        description="Echo the application-approved step; do not choose a different one"
    )
    promises_an_action: bool
    greeting: str = Field(description="One-line greeting in the customer's language")
    answer_blocks: list[AnswerBlock] = Field(
        description="Ordered customer-facing body blocks; no greeting or sign-off"
    )

    def render(self) -> str:
        """Render only the actual validated content, never its annotations."""
        if self.action != "reply" or self.promises_an_action:
            raise ValueError("Cannot render a handoff or commitment")
        return "\n\n".join(
            [
                self.greeting.strip(),
                *(block.text.strip() for block in self.answer_blocks),
                SIGN_OFF,
            ]
        )


class SupportOutcome(AgentReply):
    """Application-created result, never exposed as a model output schema."""

    approved_step: str | None = None
    reason_code: str


@dataclass(frozen=True)
class ReplyContract:
    step: str
    requirements: tuple[dict, ...]


def _contained(quote: str, source: str) -> bool:
    return bool(quote.strip()) and quote.strip() in source


def recover_order(issue: Issue, text: str) -> None:
    """Recover only an unambiguous, explicitly labelled Amazon order number."""
    matches = set(_ORDER.findall(text))
    if issue.order_number is None and len(matches) == 1:
        issue.order_number = next(iter(matches))


def plan_violation(
    plan: AnswerPlan, *, thread: str, section: str, exposed: dict[str, str]
) -> str | None:
    """Validate policy reference membership and customer evidence shape, not entailment."""
    if plan.action == "escalate":
        return None
    if plan.reason != "supported" or plan.intent == "unsupported":
        return "unsupported_reply_plan"
    if not {*GLOBAL_SECTIONS, section} <= exposed.keys():
        return "required_policy_missing"
    text = customer_text(thread)
    if any(not _contained(fact, text) for fact in plan.known_facts):
        return "unverified_customer_fact"
    records = policy_records(exposed)
    if not plan.requirements or any(
        not item.instruction.strip() or item.policy_id not in records
        for item in plan.requirements
    ):
        return "unverified_policy_requirement"
    if not any(
        records[item.policy_id].section not in GLOBAL_SECTIONS
        for item in plan.requirements
    ):
        return "missing_domain_evidence"
    if (plan.intent == "product_issue") != (plan.issue is not None):
        return "issue_intent_mismatch"
    if plan.issue is None:
        return "unexpected_issue_evidence" if plan.issue_evidence else None

    issue = plan.issue
    if {"paddle-board": "paddle-boards", "shelving": "shelving"}[
        issue.product
    ] != section:
        return "issue_section_mismatch"
    if issue.order_number is not None and not re.search(
        rf"(?<![\w-]){re.escape(issue.order_number)}(?![\w-])", text
    ):
        return "unverified_order_number"
    required = {"problem"}
    if issue.days_since_delivery is not None:
        required.add("days_since_delivery")
    if issue.valve_checked:
        required.add("valve_checked")
    if issue.part_numbers:
        required.add("part_numbers")
    if not required <= {item.field for item in plan.issue_evidence} or any(
        not _contained(item.quote, text) for item in plan.issue_evidence
    ):
        return "unverified_issue_evidence"
    return None


def build_contract(plan: AnswerPlan, exposed: dict[str, str]) -> ReplyContract:
    """Python selects the allowed next step before any customer-facing generation."""
    step = resolve_issue(plan.issue) if plan.issue else "informational-answer"
    if plan.action != "continue" or (plan.issue and step not in CUSTOMER_STEPS):
        raise ValueError("A human-only plan must not be composed")
    records = policy_records(exposed)
    requirements = []
    for item in plan.requirements:
        if item.policy_id not in records or not item.instruction.strip():
            raise ValueError("Unverified policy requirement")
        record = records[item.policy_id]
        requirements.append(
            {
                "instruction": item.instruction,
                "policy_id": record.policy_id,
                "source_id": record.source_id,
                "section": record.section,
                "quote": record.content,
            }
        )
    if step == "ask-details":
        requirements.append(
            {
                "instruction": "Request only missing mandatory information for the applicable next step; do not repeat known facts or promise an action."
            }
        )
        if plan.issue and not plan.issue.order_number:
            requirements.append(
                {
                    "instruction": "Ask for the missing order number for the applicable follow-up."
                }
            )
    elif step == "valve-check":
        requirements.append(
            {
                "instruction": "Communicate the approved customer-performed diagnostic procedure in order, including policy-supported measurements, observation period, and conditional follow-up if unsuccessful."
            }
        )
    return ReplyContract(
        step, tuple({"id": i, **item} for i, item in enumerate(requirements, 1))
    )


def composition_violation(draft: ComposedReply, contract: ReplyContract) -> str | None:
    """Validate structural coverage and final format, not semantic entailment."""
    if draft.action == "escalate" or draft.promises_an_action:
        return None  # Never repair a handoff or commitment into automation.
    if draft.approved_step != contract.step:
        return "approved_step_mismatch"
    expected = {item["id"] for item in contract.requirements}
    actual = [rid for block in draft.answer_blocks for rid in block.requirement_ids]
    if not expected or len(actual) != len(set(actual)) or set(actual) != expected:
        return "requirement_coverage_mismatch"
    if any(not block.requirement_ids for block in draft.answer_blocks):
        return "unassigned_answer_block"
    if any(not block.text.strip() for block in draft.answer_blocks):
        return "empty_answer_block"
    if not draft.greeting.strip() or any(c in draft.greeting for c in "\r\n"):
        return "invalid_greeting"
    if any(
        SIGN_OFF.casefold() in text.casefold()
        for text in [draft.greeting, *(block.text for block in draft.answer_blocks)]
    ):
        return "duplicate_sign_off"
    return reply_violation(draft.render())
