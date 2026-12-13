"""Classify only application-observed, isolated output validation failures."""

from dataclasses import dataclass
from typing import Literal

FailureKind = Literal["isolated_plan_validation", "isolated_composition_validation"]
PLAN_FAILURES = frozenset(
    {
        "unsupported_reply_plan",
        "unverified_policy_requirement",
        "missing_domain_evidence",
        "issue_intent_mismatch",
        "unexpected_issue_evidence",
        "issue_section_mismatch",
        "unverified_order_number",
        "unverified_issue_evidence",
        "unverified_delivery_age",
        "unverified_valve_completion",
        "unverified_part_numbers",
    }
)
COMPOSITION_FAILURES = frozenset(
    {
        "approved_step_mismatch",
        "requirement_coverage_mismatch",
        "unassigned_answer_block",
        "empty_answer_block",
        "invalid_greeting",
        "duplicate_sign_off",
        "brand_format",
    }
)


class IsolatedOutputValidationFailure(RuntimeError):
    def __init__(self, kind: FailureKind, code: str):
        self.kind = kind
        self.code = code
        super().__init__(code)


@dataclass
class ValidationAttempts:
    """Request-local; never share retry state between concurrent workflows."""

    count: int = 0
    all_isolated: bool = True
    last_code: str | None = None

    def reject(self, code: str, allowed: frozenset[str]) -> None:
        self.count += 1
        self.last_code = code
        self.all_isolated = self.all_isolated and code in allowed

    def exhausted_code(self) -> str | None:
        return self.last_code if self.count >= 2 and self.all_isolated else None
