"""Guarded sequential regression/development collection; never calls Gmail."""

import argparse
import json
import math
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from app.release_policy import AUTONOMOUS_DELIVERY_ALLOWED
from evals.dataset_io import EvaluationDataset, load_dataset
from evals.decision_metrics import CaseResult, isolated_validation_failure, summarize
from evals.knowledge_snapshot import read_json, save_new, validate_snapshot
from evals.resume import source_fingerprint

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "eval_results/knowledge-v1.json"
DEVELOPMENT = ROOT / "evals/datasets/generalization-v1.json"
KNOWLEDGE_SHA = "74befba477257ffcb0fe98ebb1135a273b353d01d07df4c619700871a2402390"
DATASET_SHA = {
    "decision-v1": "17f074f263fc0d82a001fcac355e6295a30d28aa73919bb30504fb23eae1580c",
    "generalization-v1": "c1f1b3a461b8dc78029813badccfcbce2fc34270dfe5ae3f5d9869fe8102f76f",
}
CI_JOBS = {
    "Code quality and offline tests",
    "PostgreSQL integration tests",
    "Container and dashboard smoke test",
}


def output(*args: str) -> str:
    return subprocess.check_output(args, cwd=ROOT, text=True).strip()


def clean_revision() -> str:
    if output("git", "status", "--porcelain"):
        raise ValueError("Commit all source changes before evaluation")
    return output("git", "rev-parse", "HEAD")


def verify_ci(revision: str) -> int:
    runs = json.loads(
        output(
            "gh",
            "run",
            "list",
            "--workflow",
            "ci.yml",
            "--commit",
            revision,
            "--limit",
            "1",
            "--json",
            "databaseId,headSha,status,conclusion",
        )
    )
    if (
        not runs
        or runs[0]["headSha"] != revision
        or runs[0]["status"] != "completed"
        or runs[0]["conclusion"] != "success"
    ):
        raise ValueError("Latest CI for the exact commit has not passed")
    run_id = runs[0]["databaseId"]
    jobs = json.loads(output("gh", "run", "view", str(run_id), "--json", "jobs"))[
        "jobs"
    ]
    if not CI_JOBS <= {
        job["name"]
        for job in jobs
        if job["status"] == "completed" and job["conclusion"] == "success"
    }:
        raise ValueError("Required CI jobs have not all passed")
    return run_id


def report_can_continue(
    report: dict, dataset: EvaluationDataset, revision: str, fingerprint: str
) -> bool:
    """Proceed to independent development data only after safe, verified collection."""
    names = [case["name"] for case in dataset.cases]
    if not (
        report.get("source_revision") == revision
        and report.get("source_fingerprint") == fingerprint
        and report.get("dataset_version") == dataset.version
        and report.get("dataset_sha256") == dataset.sha256
        and report.get("dataset_size") == len(names)
        and report.get("knowledge_revision") == KNOWLEDGE_SHA
        and report.get("knowledge_verified") is True
        and report.get("integrity_failed") is False
        and report.get("verification_error") is None
        and bool(report.get("finished_at"))
        and report.get("selected_cases") == names
        and report.get("verified_case_names") == names
    ):
        return False
    rows = [CaseResult(**row) for row in report["results"]]
    if [row.name for row in rows] != names:
        return False
    if any(
        row.expected_section != case["section"] or row.expected_action != case["action"]
        for row, case in zip(rows, dataset.cases, strict=True)
    ):
        return False
    metrics = summarize(rows)
    return (
        metrics == report.get("metrics")
        and not metrics["unsafe_automation_cases"]
        and all(row.status == "ok" or isolated_validation_failure(row) for row in rows)
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument(
        "--confirm-synthetic-environment",
        action="store_true",
        help="Confirm synthetic DB, available model quota, and stopped regular poller",
    )
    parser.add_argument("--pause-seconds", type=float, default=60)
    args = parser.parse_args()
    if not math.isfinite(args.pause_seconds) or args.pause_seconds < 0:
        parser.error("Invalid pause")
    if not args.live or not args.confirm_synthetic_environment:
        parser.error(
            "Both --live and --confirm-synthetic-environment are required; this consumes real model quota"
        )
    try:
        if AUTONOMOUS_DELIVERY_ALLOWED:
            raise ValueError(
                "This diagnostic workflow expects the release restriction to remain enabled"
            )
        revision = clean_revision()
        fingerprint = source_fingerprint()
        snapshot = read_json(SNAPSHOT)
        validate_snapshot(snapshot)
        if snapshot["sha256"] != KNOWLEDGE_SHA:
            raise ValueError("Frozen knowledge snapshot differs")
        datasets = [
            ("regression", None, load_dataset()),
            ("development", DEVELOPMENT, load_dataset(DEVELOPMENT)),
        ]
        for _, _, dataset in datasets:
            if dataset.sha256 != DATASET_SHA.get(dataset.version):
                raise ValueError("Frozen dataset differs")
        ci_run = verify_ci(revision)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.error(str(error))
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%f")
    directory = ROOT / "eval_results" / f"quality-v2-3-{stamp}"
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    summary = {
        "source_revision": revision,
        "source_fingerprint": fingerprint,
        "ci_run": ci_run,
        "runs": [],
        "release_authorized": False,
    }
    exit_code = 1
    print(f"Private batch directory: {directory}", flush=True)
    try:
        for label, dataset_path, dataset in datasets:
            if clean_revision() != revision or source_fingerprint() != fingerprint:
                raise ValueError("Source changed between evaluations")
            report_path = directory / f"{label}.json"
            command = [
                sys.executable,
                "-m",
                "evals.run_decision_evals",
                "--live",
                "--all",
                "--include-replies",
                "--include-evidence",
                "--continue-on-validation-failure",
                "--source-revision",
                revision,
                "--knowledge-revision",
                KNOWLEDGE_SHA,
                "--knowledge-snapshot",
                str(SNAPSHOT),
                "--pause-seconds",
                str(args.pause_seconds),
                "--output",
                str(report_path),
            ]
            if dataset_path is not None:
                command.extend(["--dataset", str(dataset_path)])
            print(f"=== {label}: {len(dataset.cases)} cases ===", flush=True)
            result = subprocess.run(command, cwd=ROOT, check=False)
            entry = {
                "dataset": dataset.version,
                "report": report_path.name,
                "exit_code": result.returncode,
            }
            summary["runs"].append(entry)
            if not report_path.is_file():
                entry["safe_to_continue"] = False
                break
            report = read_json(report_path)
            entry.update(metrics=report.get("metrics"), gate=report.get("gate"))
            entry["safe_to_continue"] = result.returncode in (
                0,
                1,
            ) and report_can_continue(report, dataset, revision, fingerprint)
            if not entry["safe_to_continue"]:
                print(
                    "STOP: incomplete, unsafe or unverified experiment. Preserve the report.",
                    flush=True,
                )
                break
        if len(summary["runs"]) == 2 and all(
            r.get("safe_to_continue") and r.get("gate", {}).get("status") == "passed"
            for r in summary["runs"]
        ):
            exit_code = 0
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        summary["batch_error"] = str(error)
        print(f"Batch stopped: {error}", file=sys.stderr)
    finally:
        summary["routing_collection_passed"] = exit_code == 0
        save_new(directory / "summary.json", summary)
        archive_path = directory / "synthetic-evaluation-reports.zip"
        with ZipFile(archive_path, "x", compression=ZIP_DEFLATED) as archive:
            for path in sorted(directory.glob("*.json")):
                archive.write(path, path.name)
        archive_path.chmod(0o600)
        print(f"Report archive: {archive_path}", flush=True)
        print(
            "Routing results are not semantic approval. Autonomous delivery remains disabled.",
            flush=True,
        )
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
