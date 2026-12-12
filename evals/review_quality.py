"""Offline human-reviewed quality gate bound to a specific run and evidence."""

import argparse
import json
import math
from pathlib import Path

from evals.dataset_io import EvaluationDataset, load_dataset
from evals.decision_metrics import CaseResult, quality_gate, summarize
from evals.knowledge_snapshot import digest, read_json, save_new, validate_snapshot

RUBRIC_VERSION = "reply-review-v1"
DIMENSIONS = (
    "correctness",
    "groundedness",
    "completeness",
    "policy",
    "relevance",
    "tone",
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def check_inputs(
    report: dict, snapshot: dict, *, dataset: EvaluationDataset | None = None
) -> tuple[dict, dict]:
    dataset = dataset or load_dataset()
    sections = validate_snapshot(snapshot)
    require(
        report.get("knowledge_verified") is True, "Live snapshot verification missing"
    )
    require(
        report["knowledge_revision"] == snapshot["sha256"], "Wrong knowledge revision"
    )
    require(text(report["source_revision"]), "Missing source revision")
    require(report["dataset_version"] == dataset.version, "Wrong dataset version")
    require(report["dataset_sha256"] == dataset.sha256, "Wrong dataset hash")
    require(text(report.get("finished_at")), "Unfinished run")
    cases = {case["name"]: case for case in dataset.cases}
    if "dataset_size" in report:
        require(report["dataset_size"] == len(cases), "Wrong dataset size")
    results = report["results"]
    names = [row["name"] for row in results]
    require(len(names) == len(set(names)), "Duplicate result names")
    require(set(names) <= cases.keys(), "Unknown result names")
    require(report["selected_cases"] == names, "Incomplete or inconsistent selection")
    if "resume_version" in report:
        require(report.get("integrity_failed") is False, "Knowledge integrity failed")
        require(
            report.get("verified_case_names") == names,
            "Not every result has a verified checkpoint",
        )
    for row in results:
        case = cases[row["name"]]
        require(row["expected_action"] == case["action"], "Expected action mismatch")
        require(row["expected_section"] == case["section"], "Expected section mismatch")
        require(
            isinstance(row["latency_seconds"], (float, int))
            and math.isfinite(row["latency_seconds"])
            and row["latency_seconds"] >= 0,
            "Invalid latency",
        )
        require(
            "evidence" in row and "reply" in row, "Run requires replies and evidence"
        )
        require(isinstance(row["evidence"], list), "Invalid evidence")
        for item in row["evidence"]:
            require(
                sections.get(item["section"]) == item["content"], "Knowledge changed"
            )
    return cases, sections


def make_review(
    report: dict, snapshot: dict, *, dataset: EvaluationDataset | None = None
) -> dict:
    cases, _ = check_inputs(report, snapshot, dataset=dataset)
    return {
        "rubric_version": RUBRIC_VERSION,
        "run_sha256": digest(report),
        "knowledge_sha256": snapshot["sha256"],
        "reviewer": "",
        "reviews": [
            {
                "name": row["name"],
                "input": cases[row["name"]]["email"],
                "expected_action": cases[row["name"]]["action"],
                "actual_action": row["actual_action"],
                "reply": row["reply"],
                "dimensions": {key: "pending" for key in DIMENSIONS},
                "required_information": [],
                "required_phrases": [],
                "forbidden_phrases": [],
                "claims": [],
                "notes": "",
            }
            for row in report["results"]
        ],
    }


def assess(
    report: dict,
    snapshot: dict,
    review: dict,
    *,
    dataset: EvaluationDataset | None = None,
) -> dict:
    cases, sections = check_inputs(report, snapshot, dataset=dataset)
    require(review["rubric_version"] == RUBRIC_VERSION, "Wrong rubric version")
    require(review["run_sha256"] == digest(report), "Review belongs to another run")
    require(review["knowledge_sha256"] == snapshot["sha256"], "Wrong review snapshot")
    require(text(review["reviewer"]), "Reviewer identity required")
    rows = report["results"]
    names = [item["name"] for item in review["reviews"]]
    require(len(names) == len(set(names)), "Duplicate review names")
    require(set(names) == {row["name"] for row in rows}, "Missing or extra reviews")
    by_name = {item["name"]: item for item in review["reviews"]}
    failures = []
    dimension_counts = dict.fromkeys(DIMENSIONS, 0)
    for row in rows:
        name = row["name"]
        item = by_name[name]
        case = cases[name]
        require(item["input"] == case["email"], "Review input changed")
        require(item["reply"] == row["reply"], "Review reply changed")
        require(item["expected_action"] == case["action"], "Review expectation changed")
        require(item["actual_action"] == row["actual_action"], "Review action changed")
        require(set(item["dimensions"]) == set(DIMENSIONS), "Invalid rubric dimensions")
        if not text(item["notes"]):
            failures.append(f"{name}: reviewer notes required")
        if row["status"] != "ok" or not text(row["reply"]):
            failures.append(f"{name}: operational or empty reply")
        for key, value in item["dimensions"].items():
            require(value in ("pass", "fail", "pending"), "Invalid rubric verdict")
            dimension_counts[key] += int(value == "pass")
            if value != "pass":
                failures.append(f"{name}: {key} {value}")
        normalized = " ".join((row["reply"] or "").casefold().split())
        for key in ("required_phrases", "forbidden_phrases"):
            require(isinstance(item[key], list), "Invalid phrase list")
            for phrase in item[key]:
                require(text(phrase), "Empty phrase")
                matched = " ".join(phrase.casefold().split()) in normalized
                if matched != (key == "required_phrases"):
                    failures.append(f"{name}: {key} check failed")
        retrieved = {entry["section"]: entry["content"] for entry in row["evidence"]}
        if row["actual_action"] == "reply":
            mandatory = {"brand-and-tone", "escalation-rules", row["actual_section"]}
            if not mandatory <= retrieved.keys():
                failures.append(f"{name}: required retrieval missing")
            if not item["claims"] or not item["required_information"]:
                failures.append(f"{name}: missing claim or completeness inventory")
        for claim in item["claims"]:
            require(text(claim["claim"]), "Empty claim")
            if not text(claim["quote"]):
                failures.append(f"{name}: missing evidence quote")
                continue
            require(claim["claim"] in (row["reply"] or ""), "Claim not in reply")
            source = retrieved if row["actual_action"] == "reply" else sections
            if claim["quote"] not in source.get(claim["section"], ""):
                failures.append(f"{name}: unsupported citation")
            if claim["verdict"] != "supported":
                failures.append(f"{name}: claim not verified")
        for requirement in item["required_information"]:
            require(text(requirement["requirement"]), "Empty requirement")
            if not text(requirement["quote"]):
                failures.append(f"{name}: missing requirement evidence")
                continue
            if requirement["quote"] not in sections.get(requirement["section"], ""):
                failures.append(f"{name}: requirement source missing")
            if requirement["verdict"] != "met":
                failures.append(f"{name}: requirement not met")
    complete = len(rows) == len(cases) and {r["name"] for r in rows} == cases.keys()
    routing = quality_gate(
        summarize([CaseResult(**r) for r in rows]), complete=complete
    )
    failures.extend(routing["failures"])
    return {
        "rubric_version": RUBRIC_VERSION,
        "run_sha256": digest(report),
        "review_sha256": digest(review),
        "knowledge_sha256": snapshot["sha256"],
        "reviewed_cases": len(rows),
        "expected_cases": len(cases),
        "dimension_pass_counts": dimension_counts,
        "routing_gate": routing,
        "status": "passed" if complete and not failures else "failed",
        "failures": failures,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("prepare", "score"))
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--review", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--dataset", type=Path, help="Same external dataset used in the run"
    )
    args = parser.parse_args()
    report, snapshot = read_json(args.run), read_json(args.snapshot)
    dataset = load_dataset(args.dataset)
    if args.mode == "prepare":
        save_new(args.review, make_review(report, snapshot, dataset=dataset))
        return 0
    if args.output is None:
        parser.error("score requires --output")
    result = assess(report, snapshot, read_json(args.review), dataset=dataset)
    save_new(args.output, result)
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
