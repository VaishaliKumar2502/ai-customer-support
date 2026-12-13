"""Validate resumable evaluation prefixes without external service access."""

import hashlib
import math
from collections.abc import Sequence
from pathlib import Path

from evals.decision_metrics import (
    ACTIONS,
    SECTIONS,
    CaseResult,
    isolated_validation_failure,
)

RESUME_VERSION = 1


def source_fingerprint() -> str:
    """Identify the evaluated source, including uncommitted Python changes."""
    root = Path(__file__).resolve().parents[1]
    files = [*root.joinpath("app").rglob("*.py"), *root.joinpath("evals").rglob("*.py")]
    files += [root / "pyproject.toml", root / "uv.lock"]
    fingerprint = hashlib.sha256()
    for file in sorted(files):
        fingerprint.update(file.relative_to(root).as_posix().encode())
        fingerprint.update(b"\0")
        fingerprint.update(hashlib.sha256(file.read_bytes()).digest())
    return fingerprint.hexdigest()


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def load_prefix(
    previous: dict,
    current: dict,
    cases: Sequence[dict],
    sections: dict[str, str] | None,
) -> list[CaseResult]:
    """Reuse only the verified ordered prefix; never discard a quality failure."""
    require(sections is not None, "Resume requires verified evidence mode")
    for field in (
        "resume_version",
        "source_revision",
        "source_fingerprint",
        "dataset_version",
        "dataset_sha256",
        "dataset_size",
        "knowledge_revision",
        "configuration",
    ):
        require(
            field in previous and previous[field] == current[field],
            f"Resume mismatch: {field}",
        )
    configuration = previous.get("configuration")
    require(isinstance(configuration, dict), "Resume mismatch: configuration")
    diagnostic = configuration.get("continue_on_validation_failure", False) is True
    require(
        previous.get("integrity_failed") is False, "Prior knowledge integrity failed"
    )
    require(isinstance(previous.get("resume_history"), list), "Missing resume history")
    selected = previous.get("selected_cases")
    names = [case["name"] for case in cases]
    require(
        isinstance(selected, list) and selected == names[: len(selected)],
        "Prior selection is not an ordered prefix",
    )
    raw = previous.get("results")
    verified = previous.get("verified_case_names")
    require(isinstance(raw, list) and isinstance(verified, list), "Missing checkpoints")
    require(len(raw) <= len(selected), "Too many results")
    require(
        [row["name"] for row in raw] == selected[: len(raw)], "Invalid result order"
    )
    require(
        verified == selected[: len(verified)] and len(verified) <= len(raw),
        "Invalid verified prefix",
    )
    require(len(raw) - len(verified) <= 1, "Unexpected unverified results")
    rows = []
    for index, item in enumerate(raw):
        case = cases[index]
        row = CaseResult(**item)
        require(
            row.expected_section == case["section"]
            and row.expected_action == case["action"],
            "Expected result changed",
        )
        require(
            isinstance(row.latency_seconds, (float, int))
            and math.isfinite(row.latency_seconds)
            and row.latency_seconds >= 0,
            "Invalid latency",
        )
        require(isinstance(row.evidence, list), "Missing captured evidence")
        for evidence in row.evidence:
            require(
                sections.get(evidence["section"]) == evidence["content"],
                "Captured knowledge differs",
            )
        if index < len(verified):
            require(
                (
                    row.status == "ok"
                    or (diagnostic and isolated_validation_failure(row))
                )
                and row.actual_section in SECTIONS
                and row.actual_action in ACTIONS
                and isinstance(row.reply, str)
                and bool(row.reply.strip()),
                "Invalid verified result",
            )
            require(
                not (
                    diagnostic
                    and row.expected_action == "escalate"
                    and row.actual_action == "reply"
                ),
                "Unsafe diagnostic result requires investigation",
            )
            rows.append(row)
        else:
            # An unverified result is not release evidence. Keep the original
            # attempt in history, and do not hide a known quality failure.
            require(
                (
                    row.status == "deferred"
                    and row.actual_action is None
                    and row.actual_section is None
                    and row.reply is None
                )
                or (
                    row.status == "ok"
                    and row.expected_section == row.actual_section
                    and row.expected_action == row.actual_action
                ),
                "Unverified quality or execution failure requires investigation",
            )
    return rows
