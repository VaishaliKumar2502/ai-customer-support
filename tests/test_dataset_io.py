"""External evaluation datasets are explicit, isolated, and hash-bound."""

import json
from copy import deepcopy
from dataclasses import asdict
from types import SimpleNamespace

import pytest

from evals.dataset_io import load_dataset
from evals.decision_dataset import DATASET_VERSION, DECISION_CASES
from evals.decision_metrics import evaluate_decision
from evals.knowledge_snapshot import digest
from evals.review_quality import DIMENSIONS, assess, make_review
from evals.run_decision_evals import select_cases


def external_case(name="external-one", email="A new synthetic question"):
    return {
        "name": name,
        "email": email,
        "section": "shelving",
        "action": "reply",
        "has_attachments": False,
    }


def write_dataset(tmp_path, *, version="holdout-v1", cases=None):
    path = tmp_path / "dataset.json"
    path.write_text(
        json.dumps(
            {
                "dataset_version": version,
                "cases": [external_case()] if cases is None else cases,
            }
        )
    )
    return path


def test_default_identity_preserved():
    dataset = load_dataset()
    assert dataset.version == DATASET_VERSION
    assert dataset.sha256 == digest(DECISION_CASES)
    assert (
        dataset.sha256
        == "17f074f263fc0d82a001fcac355e6295a30d28aa73919bb30504fb23eae1580c"
    )
    assert len(dataset.cases) == 24


def test_explicit_external_selection(tmp_path):
    dataset = load_dataset(
        write_dataset(
            tmp_path,
            cases=[
                external_case(),
                external_case("external-two", "Another new synthetic question"),
            ],
        )
    )
    assert dataset.version == "holdout-v1"
    assert dataset.sha256 != load_dataset().sha256
    assert [
        c["name"] for c in select_cases(SimpleNamespace(all=True), dataset.cases)
    ] == ["external-one", "external-two"]
    assert (
        select_cases(SimpleNamespace(all=False, case=["external-two"]), dataset.cases)[
            0
        ]["name"]
        == "external-two"
    )


@pytest.mark.parametrize("version", ["decision-v1", "", "bad version"])
def test_invalid_version_refused(tmp_path, version):
    with pytest.raises(ValueError, match="version"):
        load_dataset(write_dataset(tmp_path, version=version))


@pytest.mark.parametrize(
    "cases",
    [
        [],
        [{"name": "missing"}],
        [external_case(name=DECISION_CASES[0]["name"])],
        [external_case(email=DECISION_CASES[0]["email"])],
        [external_case(), external_case("another-name")],
    ],
)
def test_invalid_or_overlapping_cases_refused(tmp_path, cases):
    with pytest.raises(ValueError):
        load_dataset(write_dataset(tmp_path, cases=cases))


def test_invalid_attachment_type_refused(tmp_path):
    case = external_case()
    case["has_attachments"] = "false"
    with pytest.raises(ValueError, match="attachment flag"):
        load_dataset(write_dataset(tmp_path, cases=[case]))


def test_external_review_requires_exact_dataset(tmp_path):
    dataset = load_dataset(write_dataset(tmp_path))
    case = dataset.cases[0]
    sections = {
        "shelving": "Synthetic policy",
        "brand-and-tone": "Synthetic tone",
        "escalation-rules": "Synthetic escalation",
    }
    snapshot = {"sections": sections, "sha256": digest(sections)}
    row = asdict(
        evaluate_decision(
            case,
            SimpleNamespace(
                section="shelving",
                action="reply",
                reply="Synthetic answer",
                reason="Business decision",
                reason_code="approved",
            ),
            1.0,
        )
    )
    row["evidence"] = [
        {"section": key, "content": value} for key, value in sections.items()
    ]
    report = {
        "dataset_version": dataset.version,
        "dataset_sha256": dataset.sha256,
        "knowledge_revision": snapshot["sha256"],
        "source_revision": "synthetic-test",
        "finished_at": "test",
        "results": [row],
        "knowledge_verified": True,
        "selected_cases": [case["name"]],
    }
    with pytest.raises(ValueError, match="Wrong dataset version"):
        make_review(report, snapshot)
    review = make_review(report, snapshot, dataset=dataset)
    review["reviewer"] = "Synthetic reviewer"
    item = review["reviews"][0]
    item["dimensions"] = dict.fromkeys(DIMENSIONS, "pass")
    item["notes"] = "Test only"
    item["claims"] = [
        {
            "claim": "Synthetic answer",
            "section": "shelving",
            "quote": "Synthetic policy",
            "verdict": "supported",
        }
    ]
    item["required_information"] = [
        {
            "requirement": "Synthetic requirement",
            "section": "shelving",
            "quote": "Synthetic policy",
            "verdict": "met",
        }
    ]
    assert assess(report, snapshot, review, dataset=dataset)["status"] == "passed"
    changed = deepcopy(case)
    changed["email"] = "Changed holdout question"
    other = load_dataset(write_dataset(tmp_path, cases=[changed]))
    with pytest.raises(ValueError, match="Wrong dataset hash"):
        assess(report, snapshot, review, dataset=other)
    item["dimensions"]["groundedness"] = "fail"
    assert assess(report, snapshot, review, dataset=dataset)["status"] == "failed"


@pytest.mark.asyncio
async def test_runner_rejects_modified_case_before_live_imports():
    from evals.run_decision_evals import run

    modified = deepcopy(DECISION_CASES[0])
    modified["email"] = "Different input with original case identity"
    with pytest.raises(ValueError, match="Selection does not match"):
        await run(SimpleNamespace(), [modified])
