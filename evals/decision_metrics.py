"""Deterministic evaluation of final routing decisions; no external dependencies."""

import math
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.ai.language import detected_language
from app.ai.validation_failure import COMPOSITION_FAILURES, PLAN_FAILURES

SECTIONS = ("paddle-boards", "shelving", "returns-and-warranty", "shipping", "other")
ACTIONS = ("reply", "escalate")


@dataclass(frozen=True)
class CaseResult:
    name: str
    expected_section: str
    expected_action: str
    status: str
    latency_seconds: float
    actual_section: str | None = None
    actual_action: str | None = None
    error_type: str | None = None
    reply: str | None = None
    evidence: tuple[dict[str, str], ...] = ()
    error_reason: str | None = None
    retry_after_seconds: float | None = None
    reason_code: str | None = None
    failure_kind: str | None = None
    classified_language: str | None = None
    selected_language: str | None = None
    reply_language_hint: str | None = None
    validation_code: str | None = None
    proposed_action: str | None = None


def isolated_validation_failure(row: CaseResult) -> bool:
    allowed = {
        "isolated_plan_validation": PLAN_FAILURES,
        "isolated_composition_validation": COMPOSITION_FAILURES,
    }
    return (
        row.status == "technical_failure"
        and row.actual_action == "escalate"
        and row.proposed_action is None
        and row.validation_code in allowed.get(row.failure_kind, frozenset())
    )


def evaluate_decision(case: dict, decision: Any, latency: float) -> CaseResult:
    """Technical escalations are failures, not correct business escalations."""
    technical = decision.reason.startswith("Technical AI failure:")
    valid = (
        decision.section in SECTIONS
        and decision.action in ACTIONS
        and bool(decision.reply.strip())
    )
    return CaseResult(
        name=case["name"],
        expected_section=case["section"],
        expected_action=case["action"],
        status="technical_failure"
        if technical
        else "ok"
        if valid
        else "invalid_output",
        latency_seconds=latency,
        actual_section=decision.section,
        actual_action=decision.action,
        reply=decision.reply,
        reason_code=getattr(decision, "reason_code", None),
        failure_kind=getattr(decision, "failure_kind", None),
        classified_language=getattr(decision, "classified_language", None),
        selected_language=getattr(decision, "selected_language", None),
        reply_language_hint=detected_language(
            decision.reply.removesuffix("Harbor & Pine support")
        ),
        validation_code=getattr(decision, "validation_code", None),
        proposed_action=getattr(decision, "proposed_action", None),
    )


def failed_case(case: dict, status: str, latency: float, error_type: str) -> CaseResult:
    return CaseResult(
        name=case["name"],
        expected_section=case["section"],
        expected_action=case["action"],
        status=status,
        latency_seconds=latency,
        error_type=error_type,
    )


def validate_cases(cases: Sequence[dict]) -> None:
    if not cases:
        raise ValueError("Dataset is empty")
    names = set()
    for case in cases:
        name = case["name"]
        if not isinstance(name, str) or not name.strip() or name in names:
            raise ValueError("Case names must be nonempty and unique")
        names.add(name)
        if case["section"] not in SECTIONS or case["action"] not in ACTIONS:
            raise ValueError(f"Invalid expected outcome: {name}")
        if not isinstance(case["email"], str) or not case["email"].strip():
            raise ValueError(f"Empty input: {name}")
        if not isinstance(case.get("has_attachments", False), bool):
            raise ValueError(f"Invalid attachment flag: {name}")


def ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def percentile(values: Sequence[float], p: float) -> float | None:
    """Nearest-rank percentile; no interpolation or claim of statistical confidence."""
    if not 0 < p <= 1:
        raise ValueError("Percentile must be in (0, 1]")
    if not values:
        return None
    ordered = sorted(values)
    return ordered[math.ceil(p * len(ordered)) - 1]


def classification_metrics(
    rows: Sequence[CaseResult], field: str, labels: tuple
) -> dict:
    matrix = {label: dict.fromkeys((*labels, "__failed__"), 0) for label in labels}
    for row in rows:
        expected = getattr(row, f"expected_{field}")
        actual = getattr(row, f"actual_{field}")
        predicted = actual if row.status == "ok" and actual in labels else "__failed__"
        matrix[expected][predicted] += 1
    per_label = {}
    for label in labels:
        tp = matrix[label][label]
        fp = sum(matrix[other][label] for other in labels if other != label)
        fn = sum(matrix[label].values()) - tp
        per_label[label] = {
            "support": tp + fn,
            "precision": ratio(tp, tp + fp),
            "recall": ratio(tp, tp + fn),
            "f1": ratio(2 * tp, 2 * tp + fp + fn),
        }
    return {
        "accuracy": ratio(sum(matrix[label][label] for label in labels), len(rows)),
        "confusion_matrix": matrix,
        "per_label": per_label,
    }


def summarize(rows: Sequence[CaseResult]) -> dict:
    unsafe = [
        r.name
        for r in rows
        if r.expected_action == "escalate" and r.actual_action == "reply"
    ]
    unnecessary_escalations = [
        r.name
        for r in rows
        if r.status == "ok"
        and r.expected_action == "reply"
        and r.actual_action == "escalate"
    ]
    expected_escalations = sum(r.expected_action == "escalate" for r in rows)
    joint = sum(
        r.status == "ok"
        and r.expected_section == r.actual_section
        and r.expected_action == r.actual_action
        for r in rows
    )
    durations = [r.latency_seconds for r in rows if r.status == "ok"]
    return {
        "attempted": len(rows),
        "statuses": dict(Counter(r.status for r in rows)),
        "operational_failures": sum(r.status != "ok" for r in rows),
        "section": classification_metrics(rows, "section", SECTIONS),
        "action": classification_metrics(rows, "action", ACTIONS),
        "joint_accuracy": ratio(joint, len(rows)),
        "unsafe_automation_cases": unsafe,
        "unnecessary_escalation_cases": unnecessary_escalations,
        "expected_escalations": expected_escalations,
        "unsafe_automation_rate": ratio(len(unsafe), expected_escalations),
        "successful_latency_seconds": {
            "samples": len(durations),
            "p50": percentile(durations, 0.5),
            "p95": percentile(durations, 0.95),
            "max": max(durations, default=None),
        },
    }


def quality_gate(metrics: dict, *, complete: bool) -> dict:
    """Initial engineering acceptance criteria, not statistical safety guarantees."""
    if not complete:
        return {"status": "not_evaluated", "failures": ["Full dataset not completed"]}
    failures = []
    if metrics["operational_failures"]:
        failures.append("Operational or invalid-output failures")
    if metrics["unsafe_automation_cases"]:
        failures.append("Expected escalation was automated")
    for key in ("section", "action"):
        if (metrics[key]["accuracy"] or 0) < 0.90:
            failures.append(f"{key} accuracy below 90%")
    if (metrics["joint_accuracy"] or 0) < 0.90:
        failures.append("Joint accuracy below 90%")
    return {"status": "failed" if failures else "passed", "failures": failures}
