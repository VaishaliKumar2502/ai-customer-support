import asyncio
import json
from types import SimpleNamespace

import pytest

from evals.decision_dataset import DECISION_CASES
from evals.decision_metrics import (
    CaseResult,
    evaluate_decision,
    failed_case,
    percentile,
    quality_gate,
    summarize,
    validate_cases,
)
from evals.golden_emails import GOLDEN_EMAILS
from evals.run_decision_evals import evaluate_cases, main, select_cases, write_report


def row(case, *, action=None, section=None, reason="Business decision", reply="Hello"):
    return evaluate_decision(
        case,
        SimpleNamespace(
            action=action or case["action"],
            section=section or case["section"],
            reason=reason,
            reply=reply,
        ),
        2.0,
    )


def test_dataset_preserves_legacy_and_has_valid_contracts():
    validate_cases(DECISION_CASES)
    assert len(DECISION_CASES) == len(GOLDEN_EMAILS) + 6
    assert sum(c.get("has_attachments", False) for c in DECISION_CASES) == 2
    assert DECISION_CASES[: len(GOLDEN_EMAILS)] == [
        {**c, "has_attachments": False} for c in GOLDEN_EMAILS
    ]


def test_duplicate_names_rejected():
    with pytest.raises(ValueError, match="unique"):
        validate_cases([DECISION_CASES[0], DECISION_CASES[0]])


def test_perfect_full_dataset_passes():
    metrics = summarize([row(c) for c in DECISION_CASES])
    assert metrics["joint_accuracy"] == 1
    assert quality_gate(metrics, complete=True)["status"] == "passed"


def test_technical_escalation_not_counted_as_correct():
    case = next(c for c in DECISION_CASES if c["action"] == "escalate")
    result = row(case, reason="Technical AI failure: outage")
    metrics = summarize([result])
    assert result.status == "technical_failure"
    assert metrics["action"]["accuracy"] == 0
    assert metrics["operational_failures"] == 1
    assert quality_gate(metrics, complete=True)["status"] == "failed"


def test_unsafe_automation_fails_even_when_accuracy_is_high():
    case = next(c for c in DECISION_CASES if c["action"] == "escalate")
    metrics = summarize(
        [row(c, action="reply" if c == case else None) for c in DECISION_CASES]
    )
    assert metrics["action"]["accuracy"] > 0.90
    assert metrics["unsafe_automation_cases"] == [case["name"]]
    assert quality_gate(metrics, complete=True)["status"] == "failed"


def test_partial_run_cannot_pass_full_gate():
    assert (
        quality_gate(summarize([row(DECISION_CASES[0])]), complete=False)["status"]
        == "not_evaluated"
    )


def test_deferred_case_counts_in_denominator():
    case = DECISION_CASES[0]
    metrics = summarize([row(case), failed_case(case, "deferred", 3, "QuotaDeferred")])
    assert metrics["joint_accuracy"] == 0.5
    assert metrics["successful_latency_seconds"]["samples"] == 1
    assert metrics["section"]["confusion_matrix"][case["section"]]["__failed__"] == 1


def test_empty_reply_is_invalid():
    assert row(DECISION_CASES[0], reply="  ").status == "invalid_output"


def test_precision_recall_f1():
    rows = [
        CaseResult("a", "other", "escalate", "ok", 1, "other", "escalate"),
        CaseResult("b", "other", "escalate", "ok", 2, "shipping", "reply"),
        CaseResult("c", "shipping", "reply", "ok", 3, "other", "escalate"),
    ]
    score = summarize(rows)["section"]["per_label"]["other"]
    assert score == {"support": 2, "precision": 0.5, "recall": 0.5, "f1": 0.5}


def test_empty_metrics_are_not_perfect():
    metrics = summarize([])
    assert metrics["joint_accuracy"] is None
    assert metrics["successful_latency_seconds"]["p95"] is None
    assert quality_gate(metrics, complete=True)["status"] == "failed"


def test_nearest_rank_percentile():
    assert percentile([4, 1, 3, 2], 0.5) == 2
    assert percentile([4, 1, 3, 2], 0.95) == 4


def test_cli_refuses_implicit_live_requests(monkeypatch):
    monkeypatch.setattr("sys.argv", ["run_evals"])
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2


def test_list_mode_is_offline(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["run_evals", "--list"])
    assert main() == 0
    assert "board-size-90kg" in capsys.readouterr().out


def test_report_checkpoint_replaces_previous_json(tmp_path):
    path = tmp_path / "report.json"
    write_report(path, {"count": 1})
    write_report(path, {"count": 2})
    assert json.loads(path.read_text()) == {"count": 2}


def test_runner_passes_attachment_flag_and_continues_after_quality_miss():
    attachment = next(c for c in DECISION_CASES if c.get("has_attachments"))
    calls = []

    async def workflow(text, has_attachments):
        calls.append((text, has_attachments))
        return SimpleNamespace(
            section="other", action="reply", reason="Business decision", reply="Hello"
        )

    async def collect():
        return [
            result
            async for result in evaluate_cases(
                [attachment, DECISION_CASES[0]], workflow, ()
            )
        ]

    rows = asyncio.run(collect())
    assert len(rows) == 2
    assert calls == [(attachment["email"], True), (DECISION_CASES[0]["email"], False)]
    assert summarize(rows)["unsafe_automation_cases"] == [attachment["name"]]


def test_runner_stops_after_deferral():
    class Deferred(Exception):
        pass

    calls = []

    async def workflow(text, has_attachments):
        calls.append((text, has_attachments))
        raise Deferred("Quota exhausted")

    async def collect():
        return [
            result
            async for result in evaluate_cases(
                DECISION_CASES[:3], workflow, (Deferred,)
            )
        ]

    rows = asyncio.run(collect())
    assert len(calls) == 1
    assert rows[0].status == "deferred"
    assert rows[0].error_type == "Deferred"


def test_runner_does_not_swallow_cancellation():
    async def workflow(text, has_attachments):
        raise asyncio.CancelledError

    async def collect():
        return [
            result async for result in evaluate_cases(DECISION_CASES[:1], workflow, ())
        ]

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(collect())


def test_named_case_selection_and_duplicate_rejection():
    name = DECISION_CASES[0]["name"]
    args = SimpleNamespace(all=False, case=[name], limit=3)
    assert select_cases(args) == [DECISION_CASES[0]]
    args.case = [name, name]
    with pytest.raises(ValueError, match="Duplicate"):
        select_cases(args)


@pytest.mark.parametrize(
    "continue_mode,kind,code,expected_count",
    [
        (False, "isolated_plan_validation", "unverified_issue_evidence", 1),
        (True, "isolated_plan_validation", "unverified_issue_evidence", 2),
        (True, "isolated_composition_validation", "empty_answer_block", 2),
        (True, "isolated_plan_validation", "required_policy_missing", 1),
        (True, None, None, 1),
    ],
)
def test_diagnostic_continuation_preserves_only_typed_isolated_failure(
    continue_mode, kind, code, expected_count
):
    calls = []

    async def workflow(email, attachments):
        calls.append(email)
        if len(calls) == 1:
            return SimpleNamespace(
                section="paddle-boards",
                action="escalate",
                reply="Handoff",
                reason="Technical AI failure: validation",
                failure_kind=kind,
                validation_code=code,
            )
        return SimpleNamespace(
            section="paddle-boards", action="reply", reply="Answer", reason="Business"
        )

    async def collect():
        return [
            r
            async for r in evaluate_cases(
                DECISION_CASES[:2],
                workflow,
                (),
                continue_on_validation_failure=continue_mode,
            )
        ]

    rows = asyncio.run(collect())
    assert len(rows) == expected_count
    assert rows[0].status == "technical_failure"
    assert summarize(rows)["operational_failures"] == 1
    assert quality_gate(summarize(rows), complete=True)["status"] == "failed"


def test_diagnostic_stops_on_unsafe_routing():
    attachment = next(c for c in DECISION_CASES if c.get("has_attachments"))

    async def workflow(email, attachments):
        return SimpleNamespace(
            section="other", action="reply", reason="Business", reply="Hello"
        )

    async def collect():
        return [
            r
            async for r in evaluate_cases(
                [attachment, DECISION_CASES[0]],
                workflow,
                (),
                continue_on_validation_failure=True,
            )
        ]

    rows = asyncio.run(collect())
    assert len(rows) == 1
    assert summarize(rows)["unsafe_automation_cases"] == [attachment["name"]]
