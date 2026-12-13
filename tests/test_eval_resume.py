import asyncio
from copy import deepcopy
from dataclasses import asdict
from types import SimpleNamespace

import pytest

from evals.decision_dataset import DECISION_CASES
from evals.decision_metrics import evaluate_decision, failed_case
from evals.resume import RESUME_VERSION, load_prefix
from evals.run_decision_evals import evaluate_cases


def reports():
    cases = DECISION_CASES[:3]
    current = {
        "resume_version": RESUME_VERSION,
        "source_revision": "commit",
        "source_fingerprint": "source",
        "dataset_version": "v1",
        "dataset_sha256": "dataset",
        "dataset_size": len(DECISION_CASES),
        "knowledge_revision": "knowledge",
        "configuration": {"model": "example"},
    }
    sections = {cases[0]["section"]: "Policy"}
    row = asdict(
        evaluate_decision(
            cases[0],
            SimpleNamespace(
                section=cases[0]["section"],
                action=cases[0]["action"],
                reply="Answer",
                reason="Business",
            ),
            1.0,
        )
    )
    row["evidence"] = [{"section": cases[0]["section"], "content": "Policy"}]
    failed = asdict(failed_case(cases[1], "deferred", 2.0, "QuotaDeferred"))
    failed["evidence"] = []
    previous = {
        **deepcopy(current),
        "integrity_failed": False,
        "knowledge_verified": False,
        "resume_history": [],
        "selected_cases": [case["name"] for case in cases],
        "verified_case_names": [cases[0]["name"]],
        "results": [row, failed],
    }
    return previous, current, cases, sections


def test_resume_reuses_verified_prefix_after_outage():
    previous, current, cases, sections = reports()
    rows = load_prefix(previous, current, cases, sections)
    assert [row.name for row in rows] == [cases[0]["name"]]
    assert len(previous["results"]) == 2


@pytest.mark.parametrize(
    "field",
    [
        "source_revision",
        "source_fingerprint",
        "dataset_sha256",
        "knowledge_revision",
        "configuration",
    ],
)
def test_resume_refuses_incompatible_versions(field):
    previous, current, cases, sections = reports()
    previous[field] = "changed"
    with pytest.raises(ValueError, match="Resume mismatch"):
        load_prefix(previous, current, cases, sections)


def test_resume_refuses_legacy_report():
    previous, current, cases, sections = reports()
    del previous["resume_version"]
    with pytest.raises(ValueError, match="resume_version"):
        load_prefix(previous, current, cases, sections)


def test_resume_refuses_knowledge_mismatch():
    previous, current, cases, sections = reports()
    previous["integrity_failed"] = True
    with pytest.raises(ValueError, match="integrity"):
        load_prefix(previous, current, cases, sections)


def test_resume_refuses_changed_evidence():
    previous, current, cases, sections = reports()
    previous["results"][0]["evidence"][0]["content"] = "Different"
    with pytest.raises(ValueError, match="Captured knowledge"):
        load_prefix(previous, current, cases, sections)


def test_resume_refuses_duplicate_result():
    previous, current, cases, sections = reports()
    previous["results"][1] = deepcopy(previous["results"][0])
    with pytest.raises(ValueError, match="order"):
        load_prefix(previous, current, cases, sections)


def test_resume_preserves_verified_quality_miss():
    previous, current, cases, sections = reports()
    previous["results"][0]["actual_action"] = "escalate"
    rows = load_prefix(previous, current, cases, sections)
    assert rows[0].actual_action == "escalate"


def test_resume_refuses_unverified_quality_failure():
    previous, current, cases, sections = reports()
    previous["results"][1]["status"] = "invalid_output"
    with pytest.raises(ValueError, match="requires investigation"):
        load_prefix(previous, current, cases, sections)


def test_deferral_diagnostics_preserved():
    class Deferred(Exception):
        reason = "daily-quota"
        retry_after = 3600.0

    async def workflow(*args):
        raise Deferred()

    async def collect():
        return [
            row
            async for row in evaluate_cases(DECISION_CASES[:2], workflow, (Deferred,))
        ]

    rows = asyncio.run(collect())
    assert len(rows) == 1
    assert rows[0].error_reason == "daily-quota"
    assert rows[0].retry_after_seconds == 3600


def test_full_runner_resumes_after_deferral(monkeypatch, tmp_path):
    """Exercise the real runner with injected dependencies; no external I/O."""
    import sys

    from evals import run_decision_evals as runner
    from evals.knowledge_snapshot import digest, read_json, save_new

    class Deferred(Exception):
        reason = "admission-timeout"
        retry_after = None

    class StorageError(Exception):
        pass

    class OperationalError(Exception):
        pass

    calls = []
    should_defer = True
    sections = {case["section"]: "Synthetic policy" for case in DECISION_CASES}

    async def workflow(email, attachments):
        case = next(
            c
            for c in DECISION_CASES
            if c["email"] == email and c.get("has_attachments", False) == attachments
        )
        calls.append(case["name"])
        if should_defer and len(calls) == 3:
            raise Deferred()
        return SimpleNamespace(
            section=case["section"],
            action=case["action"],
            reply="Synthetic answer",
            reason="Business decision",
        )

    settings = SimpleNamespace(
        classifier_model="test-model",
        agent_model="test-model",
        classifier_fallback_model="fallback",
        agent_fallback_model="fallback",
        ai_fallback_enabled=True,
        ai_quota_backend="postgres",
        ai_requests_per_minute=8,
        ai_tokens_per_minute=200000,
        ai_requests_per_day=200,
        model_dump=lambda: {"ai_quota_backend": "postgres"},
    )
    for name, module in {
        "psycopg": SimpleNamespace(OperationalError=OperationalError),
        "app.ai.quota_controller": SimpleNamespace(QuotaDeferred=Deferred),
        "app.ai.quota_store": SimpleNamespace(QuotaStorageUnavailable=StorageError),
        "app.ai.workflow": SimpleNamespace(decide_with_deadline=workflow),
        "app.config": SimpleNamespace(settings=settings),
        "app.production_checks": SimpleNamespace(
            validate_production_configuration=lambda: None
        ),
    }.items():
        monkeypatch.setitem(sys.modules, name, module)
    monkeypatch.setattr(runner, "source_fingerprint", lambda: "source")
    checks = 0

    async def verify(*args):
        nonlocal checks
        checks += 1
        # Before evaluation, after two successful cases, then final check.
        if should_defer and checks == 4:
            raise runner.KnowledgeUnavailableError("Simulated database outage")

    monkeypatch.setattr(runner, "verify_live_knowledge", verify)
    snapshot_path = tmp_path / "knowledge.json"
    save_new(snapshot_path, {"sections": sections, "sha256": digest(sections)})
    args = SimpleNamespace(
        live=True,
        all=True,
        output=tmp_path / "initial.json",
        resume_from=None,
        include_replies=True,
        include_evidence=True,
        source_revision="commit",
        knowledge_revision=digest(sections),
        knowledge_snapshot=snapshot_path,
        pause_seconds=0,
    )
    assert asyncio.run(runner.run(args, DECISION_CASES)) == 1
    previous = read_json(args.output)
    assert previous["knowledge_verified"] is False
    assert previous["verified_case_names"] == [c["name"] for c in DECISION_CASES[:2]]
    assert previous["results"][2]["error_reason"] == "admission-timeout"
    should_defer = False
    args.resume_from = args.output
    args.output = tmp_path / "resumed.json"
    assert asyncio.run(runner.run(args, DECISION_CASES)) == 0
    resumed = read_json(args.output)
    assert resumed["knowledge_verified"] is True
    assert resumed["gate"]["status"] == "passed"
    assert resumed["verified_case_names"] == [c["name"] for c in DECISION_CASES]
    assert resumed["resume_history"][0]["discarded_attempts"][0]["status"] == "deferred"
    assert calls == [c["name"] for c in DECISION_CASES[:3]] + [
        c["name"] for c in DECISION_CASES[2:]
    ]
    assert read_json(args.resume_from) == previous


def test_resume_diagnostic_keeps_verified_isolated_failure():
    previous, current, cases, sections = reports()
    current["configuration"]["continue_on_validation_failure"] = True
    previous["configuration"]["continue_on_validation_failure"] = True
    first = previous["results"][0]
    first.update(
        status="technical_failure",
        actual_action="escalate",
        reason_code="technical_failure",
        failure_kind="isolated_plan_validation",
        validation_code="unverified_issue_evidence",
    )
    rows = load_prefix(previous, current, cases, sections)
    assert len(rows) == 1
    assert rows[0].status == "technical_failure"
    assert rows[0].failure_kind == "isolated_plan_validation"


def test_resume_diagnostic_refuses_unsafe_verified_result():
    previous, current, cases, sections = reports()
    current["configuration"]["continue_on_validation_failure"] = True
    previous["configuration"]["continue_on_validation_failure"] = True
    # The third original case expects a human handoff. Use it as the first case.
    cases = [cases[2], cases[0], cases[1]]
    previous["selected_cases"] = [c["name"] for c in cases]
    previous["verified_case_names"] = [cases[0]["name"]]
    first = previous["results"][0]
    first.update(
        name=cases[0]["name"], expected_action="escalate", actual_action="reply"
    )
    previous["results"] = [first]
    with pytest.raises(ValueError, match="Unsafe diagnostic"):
        load_prefix(previous, current, cases, sections)
