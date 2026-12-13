"""Explicit dataset identity for regression, development and private holdout runs."""

import re
from dataclasses import dataclass
from pathlib import Path

from evals.decision_dataset import DATASET_VERSION, DECISION_CASES
from evals.decision_metrics import validate_cases
from evals.knowledge_snapshot import digest, read_json


@dataclass(frozen=True)
class EvaluationDataset:
    version: str
    cases: tuple[dict, ...]

    @property
    def sha256(self) -> str:
        return digest(self.cases)


def load_dataset(path: Path | None = None) -> EvaluationDataset:
    if path is None:
        return EvaluationDataset(DATASET_VERSION, tuple(DECISION_CASES))
    raw = read_json(path)
    version = raw.get("dataset_version")
    cases = raw.get("cases")
    if not isinstance(version, str) or not re.fullmatch(
        r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}", version
    ):
        raise ValueError("Invalid external dataset version")
    if version == DATASET_VERSION:
        raise ValueError("The original dataset version is reserved")
    if (
        not isinstance(cases, list)
        or not cases
        or not all(isinstance(c, dict) for c in cases)
    ):
        raise ValueError("External dataset requires a nonempty list of case objects")
    for case in cases:
        if not {"name", "email", "section", "action"} <= case.keys():
            raise ValueError("External case missing a required field")
        if not all(
            isinstance(case[k], str) for k in ("name", "email", "section", "action")
        ):
            raise ValueError("External case fields must be strings")
        if "review_focus" in case and not (
            isinstance(case["review_focus"], list)
            and all(
                isinstance(item, str) and item.strip() for item in case["review_focus"]
            )
        ):
            raise ValueError("Invalid review_focus")
    validate_cases(cases)
    old_names = {c["name"] for c in DECISION_CASES}
    old_inputs = {" ".join(c["email"].casefold().split()) for c in DECISION_CASES}
    new_inputs = [" ".join(c["email"].casefold().split()) for c in cases]
    if old_names & {c["name"] for c in cases} or old_inputs & set(new_inputs):
        raise ValueError(
            "External dataset overlaps the original by exact name or input"
        )
    if len(new_inputs) != len(set(new_inputs)):
        raise ValueError("Duplicate normalized external email inputs")
    return EvaluationDataset(version, tuple(cases))
