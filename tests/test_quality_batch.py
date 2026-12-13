from dataclasses import asdict
from types import SimpleNamespace

from evals.dataset_io import load_dataset
from evals.decision_metrics import evaluate_decision, summarize
from evals.run_quality_batch import KNOWLEDGE_SHA, report_can_continue


def sample():
    dataset = load_dataset()
    rows = [
        evaluate_decision(
            case,
            SimpleNamespace(
                section=case["section"],
                action=case["action"],
                reply="Synthetic",
                reason="Business",
            ),
            1,
        )
        for case in dataset.cases
    ]
    names = [case["name"] for case in dataset.cases]
    report = {
        "source_revision": "revision",
        "source_fingerprint": "fingerprint",
        "dataset_version": dataset.version,
        "dataset_sha256": dataset.sha256,
        "dataset_size": len(names),
        "knowledge_revision": KNOWLEDGE_SHA,
        "knowledge_verified": True,
        "integrity_failed": False,
        "verification_error": None,
        "finished_at": "finished",
        "selected_cases": names,
        "verified_case_names": names,
        "results": [asdict(row) for row in rows],
        "metrics": summarize(rows),
    }
    return report, dataset, rows


def test_batch_accepts_verified_complete_routing_collection():
    report, dataset, _ = sample()
    assert report_can_continue(report, dataset, "revision", "fingerprint")
    report["verified_case_names"] = []
    assert not report_can_continue(report, dataset, "revision", "fingerprint")


def test_batch_continues_only_after_explicit_isolated_failures():
    report, dataset, rows = sample()
    from dataclasses import replace

    rows[0] = replace(
        rows[0],
        status="technical_failure",
        actual_action="escalate",
        failure_kind="isolated_plan_validation",
        validation_code="unverified_issue_evidence",
    )
    report["results"] = [asdict(row) for row in rows]
    report["metrics"] = summarize(rows)
    assert report_can_continue(report, dataset, "revision", "fingerprint")
    rows[0] = replace(rows[0], failure_kind=None)
    report["results"] = [asdict(row) for row in rows]
    report["metrics"] = summarize(rows)
    assert not report_can_continue(report, dataset, "revision", "fingerprint")


def test_batch_never_continues_after_unsafe_routing():
    report, dataset, rows = sample()
    from dataclasses import replace

    index = next(i for i, row in enumerate(rows) if row.expected_action == "escalate")
    rows[index] = replace(rows[index], actual_action="reply")
    report["results"] = [asdict(row) for row in rows]
    report["metrics"] = summarize(rows)
    assert not report_can_continue(report, dataset, "revision", "fingerprint")
