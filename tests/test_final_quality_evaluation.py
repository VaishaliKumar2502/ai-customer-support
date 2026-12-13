"""The new launcher never retries unsafe decisions or reuses another revision."""

import json
from types import SimpleNamespace
from unittest.mock import Mock
from zipfile import ZipFile

from scripts import finish_quality_evaluation as runner


def test_unsafe_row_stops_before_prefix_or_model_calls(tmp_path, monkeypatch):
    report = tmp_path / "development-old.json"
    report.write_text(
        json.dumps(
            {
                "metrics": {},
                "results": [{"expected_action": "escalate", "actual_action": "reply"}],
            }
        )
    )
    monkeypatch.setattr(runner, "latest_report", lambda label: report)
    monkeypatch.setattr(runner, "check_source", lambda: None)
    prefix = Mock(side_effect=AssertionError("Unsafe result must not be resumed"))
    preflight = Mock(side_effect=AssertionError("No provider calls"))
    monkeypatch.setattr(runner, "validated_prefix", prefix)
    monkeypatch.setattr(runner, "preflight", preflight)
    assert runner.evaluate("development", None, None, {}, {}) == (report, False)
    prefix.assert_not_called()
    preflight.assert_not_called()
    monkeypatch.setattr(runner, "WORK", tmp_path)
    assert runner.package([("development", report, False)], 123) == 1
    archive_path = next(tmp_path.glob("synthetic-evaluation-reports-*.zip"))
    with ZipFile(archive_path) as archive:
        assert archive.testzip() is None
        assert json.loads(archive.read("summary.json"))["release_authorized"] is False
        assert archive.read("development.json") == report.read_bytes()


def test_incomplete_verified_checkpoint_can_resume_after_cancellation():
    report = {
        "dataset_size": 20,
        "knowledge_verified": False,
        "integrity_failed": False,
        "verification_error": None,
        "finished_at": "2026-12-13T00:00:00+00:00",
        "results": [
            {"status": "ok", "expected_action": "reply", "actual_action": "reply"}
        ],
    }
    assert runner.interrupted(report)
    report["verification_error"] = "Live knowledge differs from snapshot"
    assert not runner.interrupted(report)
    report["verification_error"] = None
    report["results"][0]["status"] = "error"
    assert not runner.interrupted(report)


def test_completed_failed_gate_is_not_retried(tmp_path, monkeypatch):
    report = tmp_path / "development-old.json"
    report.write_text(
        json.dumps({"metrics": {}, "results": [], "gate": {"status": "failed"}})
    )
    monkeypatch.setattr(runner, "latest_report", lambda label: report)
    monkeypatch.setattr(runner, "check_source", lambda: None)
    monkeypatch.setattr(runner, "validated_prefix", lambda *a: [])
    monkeypatch.setattr("evals.run_quality_batch.report_can_continue", lambda *a: True)
    preflight = Mock(side_effect=AssertionError("No rerun"))
    monkeypatch.setattr(runner, "preflight", preflight)
    assert runner.evaluate("development", SimpleNamespace(), None, {}, {}) == (
        report,
        False,
    )
    preflight.assert_not_called()


def test_new_candidate_uses_separate_directory(tmp_path, monkeypatch):
    (tmp_path / "app/ai").mkdir(parents=True)
    (tmp_path / "app/ai/pressure_policy.py").touch()
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    monkeypatch.setattr(runner, "REV", "")
    monkeypatch.setattr(runner, "FP", "")
    monkeypatch.setattr(runner, "WORK", tmp_path)
    monkeypatch.setattr(
        "evals.run_quality_batch.clean_revision", lambda: "new-revision"
    )
    monkeypatch.setattr("evals.resume.source_fingerprint", lambda: "new-fingerprint")
    monkeypatch.setattr(
        runner.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=0)
    )
    runner.initialize_candidate()
    assert runner.WORK == tmp_path / "eval_results/final-quality-new-revision"
    assert runner.latest_report("regression") is None
