"""Pure answer contracts: structural checks, not a semantic truth verifier."""

from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field

from app.ai.customer_evidence import (
    customer_records,
    customer_text,
    explicit_age,
    explicit_orders,
    explicit_parts,
    explicit_valve_completion,
    normalize_panel_aliases,
)
from app.ai.policy_records import policy_records
from app.ai.rules import CUSTOMER_STEPS, resolve_issue
from app.ai.schemas import AgentReply, Issue
from app.ai.security import SIGN_OFF, reply_violation
from app.ai.validation_failure import ValidationAttempts

GLOBAL_SECTIONS = ("brand-and-tone", "escalation-rules")
POLICY_SECTIONS = (
    *GLOBAL_SECTIONS,
    "paddle-boards",
    "shelving",
    "returns-and-warranty",
    "shipping",
    "other",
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
    evidence_ids: list[str] = Field(
        description="Application-assigned customer message IDs supporting this field"
    )


class AnswerPlan(BaseModel):
    action: Literal["continue", "escalate"]
    intent: Literal["information", "product_issue", "unsupported"]
    reason: Literal[
        "supported", "policy_escalation", "insufficient_knowledge", "uncertain"
    ]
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

    def body_texts(self) -> list[str]:
        """Remove one redundant standalone final footer, never substantive text."""
        bodies = [block.text.strip() for block in self.answer_blocks]
        if bodies:
            content, separator, footer = bodies[-1].rpartition("\n")
            if (
                separator
                and content.strip()
                and footer.strip().casefold() == SIGN_OFF.casefold()
            ):
                bodies[-1] = content.rstrip()
        return bodies

    def render(self) -> str:
        """Render only the actual validated content, never its annotations."""
        if self.action != "reply" or self.promises_an_action:
            raise ValueError("Cannot render a handoff or commitment")
        return "\n\n".join([self.greeting.strip(), *self.body_texts(), SIGN_OFF])


class SupportOutcome(AgentReply):
    """Application-created result, never exposed as a model output schema."""

    approved_step: str | None = None
    reason_code: str


@dataclass(frozen=True)
class ReplyContract:
    step: str
    requirements: tuple[dict, ...]
    validation: ValidationAttempts = field(
        default_factory=ValidationAttempts, compare=False
    )


def recover_order(issue: Issue, text: str) -> None:
    """Recover only an unambiguous, explicitly labelled Amazon order number."""
    matches = explicit_orders(text)
    if issue.order_number is None and len(matches) == 1:
        issue.order_number = next(iter(matches))


def normalize_plan(plan: AnswerPlan, thread: str) -> AnswerPlan:
    """Repair representation only; never fill an unsupported business fact.

    A numeric part alias is accepted only if the complete canonical set can be
    independently reconstructed from referenced customer records and the thread.
    All original validation checks still run on the normalized plan.
    """
    if (
        plan.action != "continue"
        or plan.issue is None
        or plan.issue.problem != "damaged-panels"
        or not plan.issue.part_numbers
    ):
        return plan
    records = customer_records(thread)
    refs = [
        item.evidence_ids
        for item in plan.issue_evidence
        if item.field == "part_numbers"
    ]
    if (
        len(refs) != 1
        or not refs[0]
        or len(refs[0]) != len(set(refs[0]))
        or not set(refs[0]) <= records.keys()
    ):
        return plan
    source = "\n".join(records[key] for key in refs[0])
    aliases = normalize_panel_aliases(
        plan.issue.part_numbers, source, customer_text(thread)
    )
    if aliases is None or aliases == plan.issue.part_numbers:
        return plan
    return plan.model_copy(
        update={"issue": plan.issue.model_copy(update={"part_numbers": aliases})}
    )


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
    if issue.order_number is not None and explicit_orders(text) != {issue.order_number}:
        return "unverified_order_number"
    required = {"problem"}
    if issue.days_since_delivery is not None:
        required.add("days_since_delivery")
    if issue.valve_checked:
        required.add("valve_checked")
    if issue.part_numbers:
        required.add("part_numbers")
    records = customer_records(thread)
    refs = {item.field: item.evidence_ids for item in plan.issue_evidence}
    if (
        len(refs) != len(plan.issue_evidence)
        or not required <= refs.keys()
        or any(
            not ids or len(ids) != len(set(ids)) or not set(ids) <= records.keys()
            for ids in refs.values()
        )
    ):
        return "unverified_issue_evidence"

    def source(field: str) -> str:
        return "\n".join(records[key] for key in refs.get(field, []))

    if issue.days_since_delivery is not None and not (
        explicit_age(source("days_since_delivery"), issue.days_since_delivery)
        and explicit_age(text, issue.days_since_delivery)
    ):
        return "unverified_delivery_age"
    if issue.valve_checked and not (
        explicit_valve_completion(source("valve_checked"))
        and explicit_valve_completion(text)
    ):
        return "unverified_valve_completion"
    if issue.part_numbers and not (
        explicit_parts(source("part_numbers"), issue.part_numbers)
        and explicit_parts(text, issue.part_numbers)
    ):
        return "unverified_part_numbers"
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
        if (
            plan.issue
            and plan.issue.problem == "slow-leak"
            and plan.issue.valve_checked
            and plan.issue.days_since_delivery is None
        ):
            requirements.append(
                {
                    "instruction": "Ask how many days ago the board arrived; do not invent the delivery age."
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
        for text in [draft.greeting, *draft.body_texts()]
    ):
        return "duplicate_sign_off"
    return reply_violation(draft.render())
