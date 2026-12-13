import asyncio
from copy import deepcopy
from dataclasses import asdict
from types import SimpleNamespace

import pytest

from app.ai.evidence import capture_evidence, record_section
from evals.decision_dataset import DATASET_VERSION, DECISION_CASES
from evals.decision_metrics import evaluate_decision
from evals.knowledge_snapshot import digest, sections_from_rows
from evals.review_quality import DIMENSIONS, assess, make_review
from evals.run_decision_evals import evaluate_cases


def sample():
    # Deliberately fictional evidence; never used as real company policy.
    sections = {c["section"]: "Synthetic rule" for c in DECISION_CASES}
    sections.update(
        {"brand-and-tone": "Synthetic tone", "escalation-rules": "Synthetic escalation"}
    )
    snapshot = {"sections": sections, "sha256": digest(sections)}
    rows = []
    for case in DECISION_CASES:
        row = asdict(
            evaluate_decision(
                case,
                SimpleNamespace(
                    section=case["section"],
                    action=case["action"],
                    reply="Synthetic answer",
                    reason="Business decision",
                ),
                1.0,
            )
        )
        row["evidence"] = (
            [
                {"section": section, "content": sections[section]}
                for section in (case["section"], "brand-and-tone", "escalation-rules")
            ]
            if case["action"] == "reply"
            else []
        )
        rows.append(row)
    report = {
        "dataset_version": DATASET_VERSION,
        "dataset_sha256": digest(DECISION_CASES),
        "knowledge_revision": snapshot["sha256"],
        "source_revision": "test-commit",
        "finished_at": "test-time",
        "results": rows,
        "knowledge_verified": True,
        "selected_cases": [c["name"] for c in DECISION_CASES],
    }
    review = make_review(report, snapshot)
    review["reviewer"] = "Test reviewer"
    for item, case in zip(review["reviews"], DECISION_CASES, strict=True):
        item["dimensions"] = dict.fromkeys(DIMENSIONS, "pass")
        item["notes"] = "Synthetic test only"
        if case["action"] == "reply":
            item["claims"] = [
                {
                    "claim": "Synthetic answer",
                    "section": case["section"],
                    "quote": "Synthetic rule",
                    "verdict": "supported",
                }
            ]
            item["required_information"] = [
                {
                    "requirement": "Synthetic requirement",
                    "section": case["section"],
                    "quote": "Synthetic rule",
                    "verdict": "met",
                }
            ]
    return report, snapshot, review


def test_full_review_passes():
    assert assess(*sample())["status"] == "passed"


@pytest.mark.parametrize("dimension", DIMENSIONS)
def test_each_dimension_blocks_gate(dimension):
    report, snapshot, review = sample()
    review["reviews"][0]["dimensions"][dimension] = "fail"
    assert assess(report, snapshot, review)["status"] == "failed"


def test_missing_claim_blocks_gate():
    report, snapshot, review = sample()
    review["reviews"][0]["claims"] = []
    assert assess(report, snapshot, review)["status"] == "failed"


def test_missing_requirement_blocks_gate():
    report, snapshot, review = sample()
    review["reviews"][0]["required_information"] = []
    assert assess(report, snapshot, review)["status"] == "failed"


def test_false_citation_blocks_gate():
    report, snapshot, review = sample()
    review["reviews"][0]["claims"][0]["quote"] = "Not present"
    assert assess(report, snapshot, review)["status"] == "failed"


def test_duplicate_case_rejected():
    report, snapshot, _ = sample()
    report["results"].append(deepcopy(report["results"][0]))
    with pytest.raises(ValueError, match="Duplicate"):
        make_review(report, snapshot)


def test_changed_knowledge_rejected():
    report, snapshot, _ = sample()
    report["results"][0]["evidence"][0]["content"] = "Changed"
    with pytest.raises(ValueError, match="Knowledge changed"):
        make_review(report, snapshot)


def test_review_from_another_run_rejected():
    report, snapshot, review = sample()
    report["source_revision"] = "different"
    with pytest.raises(ValueError, match="another run"):
        assess(report, snapshot, review)


def test_partial_run_never_passes():
    report, snapshot, review = sample()
    report["results"] = report["results"][:1]
    report["selected_cases"] = report["selected_cases"][:1]
    review["reviews"] = review["reviews"][:1]
    review["run_sha256"] = digest(report)
    assert assess(report, snapshot, review)["status"] == "failed"


def test_missing_required_retrieval_blocks_gate():
    report, snapshot, review = sample()
    report["results"][0]["evidence"] = report["results"][0]["evidence"][:1]
    review["run_sha256"] = digest(report)
    assert assess(report, snapshot, review)["status"] == "failed"


def test_capture_is_opt_in_and_nested():
    record_section("outside", "not captured")
    with capture_evidence() as outer:
        record_section("a", "one")
        with capture_evidence() as inner:
            record_section("b", "two")
        record_section("c", "three")
    record_section("outside", "not captured")
    assert [x["section"] for x in outer] == ["a", "c"]
    assert [x["section"] for x in inner] == ["b"]


def test_runner_captures_evidence_per_case():
    async def workflow(email, attachments):
        record_section("test", email)
        return SimpleNamespace(section="other", action="reply", reply="Hi", reason="OK")

    async def collect():
        return [
            row
            async for row in evaluate_cases(
                DECISION_CASES[:2], workflow, (), include_evidence=True
            )
        ]

    rows = asyncio.run(collect())
    assert [r.evidence[0]["content"] for r in rows] == [
        c["email"] for c in DECISION_CASES[:2]
    ]


def test_snapshot_matches_tool_format():
    assert sections_from_rows(
        [
            {"section": "a", "title": "First", "content": "One"},
            {"section": "a", "title": "Second", "content": "Two"},
        ]
    ) == {"a": "## First\nOne\n\n## Second\nTwo"}


def test_phrase_contracts_block_gate():
    report, snapshot, review = sample()
    review["reviews"][0]["required_phrases"] = ["missing"]
    review["reviews"][0]["forbidden_phrases"] = ["SYNTHETIC  answer"]
    result = assess(report, snapshot, review)
    assert result["status"] == "failed"
    assert sum("phrases check failed" in f for f in result["failures"]) == 2


def test_unverified_live_snapshot_rejected():
    report, snapshot, _ = sample()
    report["knowledge_verified"] = False
    with pytest.raises(ValueError, match="verification missing"):
        make_review(report, snapshot)


def test_concurrent_capture_is_task_local():
    async def task(section):
        with capture_evidence() as records:
            record_section(section, "first")
            await asyncio.sleep(0)
            record_section(section, "second")
        return records

    async def collect():
        return await asyncio.gather(task("a"), task("b"))

    a, b = asyncio.run(collect())
    assert [record["section"] for record in a] == ["a", "a"]
    assert [record["section"] for record in b] == ["b", "b"]
