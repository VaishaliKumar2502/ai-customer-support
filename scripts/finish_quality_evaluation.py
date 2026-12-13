"""Run the current committed candidate, development first, with verified recovery.
No live calls without explicit opt-in. Never reuse results from another revision.
"""

import argparse
import fcntl
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
BASE_REV = "bf76957ab79940ac7c71a4536d3a4a6179d114b2"
REV = ""
FP = ""
WORK = ROOT / "eval_results" / "uninitialized-final-quality"
SNAPSHOT = ROOT / "eval_results/knowledge-v1.json"
DEV = ROOT / "evals/datasets/generalization-v1.json"


class RecoveryError(RuntimeError):
    """An explicitly authored safe diagnostic message."""


def stamp():
    return datetime.now(UTC).strftime("%Y%m%d-%H%M%S-%f")


def settings_configuration(settings):
    return {
        "continue_on_validation_failure": True,
        "classifier_model": settings.classifier_model,
        "agent_model": settings.agent_model,
        "classifier_fallback_model": settings.classifier_fallback_model,
        "agent_fallback_model": settings.agent_fallback_model,
        "fallback_enabled": settings.ai_fallback_enabled,
        "quota_backend": settings.ai_quota_backend,
        "pause_seconds_between_cases": 60.0,
        "requests_per_minute": settings.ai_requests_per_minute,
        "tokens_per_minute": settings.ai_tokens_per_minute,
        "requests_per_day": settings.ai_requests_per_day,
        "execution_settings": {
            k: v
            for k, v in settings.model_dump().items()
            if k.startswith(("ai_", "db_"))
        },
    }


def validated_prefix(report, dataset, sections, configuration):
    from evals.decision_metrics import CaseResult, summarize
    from evals.resume import RESUME_VERSION, load_prefix
    from evals.run_quality_batch import KNOWLEDGE_SHA

    current = dict(
        resume_version=RESUME_VERSION,
        source_revision=REV,
        source_fingerprint=FP,
        dataset_version=dataset.version,
        dataset_sha256=dataset.sha256,
        dataset_size=len(dataset.cases),
        knowledge_revision=KNOWLEDGE_SHA,
        configuration=configuration,
    )
    if report["selected_cases"] != [c["name"] for c in dataset.cases]:
        raise RecoveryError("Recovery requires the original full ordered selection")
    if summarize([CaseResult(**r) for r in report["results"]]) != report["metrics"]:
        raise RecoveryError("Checkpoint metrics mismatch")
    return load_prefix(report, current, dataset.cases, sections)


def recoverable(report):
    """Only a recorded terminal deferral can be automatically retried."""
    rows = report.get("results", [])
    if not rows or report.get("integrity_failed") is not False:
        return False
    last = rows[-1]
    return (
        last.get("status") == "deferred"
        and last.get("error_type") in {"QuotaStorageUnavailable", "QuotaDeferred"}
        and last.get("actual_action") is None
        and last.get("actual_section") is None
        and last.get("reply") is None
        and not report.get("metrics", {}).get("unsafe_automation_cases")
    )


def latest_report(label):
    files = sorted(WORK.glob(f"{label}-*.json"))
    return files[-1] if files else None


def initialize_candidate():
    global REV, FP, WORK
    from evals.resume import source_fingerprint
    from evals.run_quality_batch import clean_revision

    REV = clean_revision()
    if (
        REV == BASE_REV
        or subprocess.run(
            ["git", "merge-base", "--is-ancestor", BASE_REV, REV],
            cwd=ROOT,
            check=False,
            capture_output=True,
        ).returncode
        != 0
    ):
        raise RecoveryError(
            "Install and commit the pressure-policy fix on the V2.3 branch first"
        )
    if not (ROOT / "app/ai/pressure_policy.py").is_file():
        raise RecoveryError("Pressure-policy implementation is missing")
    FP = source_fingerprint()
    WORK = ROOT / "eval_results" / f"final-quality-{REV}"


def check_source():
    from evals.resume import source_fingerprint
    from evals.run_quality_batch import clean_revision

    if clean_revision() != REV or source_fingerprint() != FP:
        raise RecoveryError("Source changed during the current candidate evaluation")


def probe():
    """Read-only probe; no quota reservation, no Gemini request, no credentials printed."""
    from app import db
    from app.config import settings
    from evals.knowledge_snapshot import (
        load_live_sections,
        read_json,
        validate_snapshot,
    )
    from evals.run_quality_batch import KNOWLEDGE_SHA

    snap = read_json(SNAPSHOT)
    if snap["sha256"] != KNOWLEDGE_SHA or load_live_sections() != validate_snapshot(
        snap
    ):
        print("STOP: live knowledge mismatch", flush=True)
        return 3
    models = {settings.classifier_model, settings.agent_model}
    if settings.ai_fallback_enabled:
        models.update(
            {settings.classifier_fallback_model, settings.agent_fallback_model}
        )
    with db.connect() as conn, conn.transaction():
        conn.execute("SET TRANSACTION READ ONLY")
        policy = conn.execute(
            """SELECT requests_per_minute, tokens_per_minute, requests_per_day,
            window_seconds, retention_days FROM public.ai_quota_policy WHERE namespace = %s""",
            (settings.ai_quota_namespace,),
        ).fetchone()
        wanted = (
            settings.ai_requests_per_minute,
            settings.ai_tokens_per_minute,
            settings.ai_requests_per_day,
            settings.ai_rate_limit_window_seconds,
            settings.ai_quota_retention_days,
        )
        if policy is None or tuple(policy.values()) != wanted:
            print("STOP: quota policy missing or mismatched", flush=True)
            return 3
        counts = conn.execute(
            """SELECT model_id, count(*) AS used FROM public.ai_quota_attempts
            WHERE namespace = %s AND admitted_at >=
            ((clock_timestamp() AT TIME ZONE 'America/Los_Angeles')::date::timestamp AT TIME ZONE 'America/Los_Angeles')
            GROUP BY model_id""",
            (settings.ai_quota_namespace,),
        ).fetchall()
        used = {row["model_id"]: row["used"] for row in counts}
        reset = conn.execute("""SELECT ((clock_timestamp() AT TIME ZONE 'America/Los_Angeles')::date + 1)::timestamp
            AT TIME ZONE 'America/Los_Angeles' AS reset""").fetchone()["reset"]
    remaining = {
        m: max(0, settings.ai_requests_per_day - used.get(m, 0)) for m in sorted(models)
    }
    print(
        "Read-only database check passed. Local daily reservation headroom:",
        remaining,
        flush=True,
    )
    print("Local quota day resets:", reset.isoformat(), flush=True)
    if not any(remaining.values()):
        print("STOP: all configured model budgets exhausted", flush=True)
        return 4
    return 0


def preflight():
    # Bound even a hung driver cancellation by running read-only checks in a child.
    for attempt in range(3):
        try:
            result = subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), "--probe-only"],
                cwd=ROOT,
                timeout=45,
                check=False,
            )
            if result.returncode == 0:
                return True
            if result.returncode in (3, 4):
                return False
        except subprocess.TimeoutExpired:
            print(
                "Read-only database check timed out; no model request sent.", flush=True
            )
        if attempt < 2:
            time.sleep(10 * (attempt + 1))
    return False


def unsafe_report(report):
    return bool(report.get("metrics", {}).get("unsafe_automation_cases")) or any(
        row.get("expected_action") == "escalate" and row.get("actual_action") == "reply"
        for row in report.get("results", [])
    )


def interrupted(report):
    """A safe incomplete checkpoint may be resumed after interruption or DB loss.

    The runner writes finished_at even on cancellation. Do not depend on its
    absence; instead require a recoverable verification state and verified prefix.
    The caller must still validate identity, ordered rows and evidence.
    """
    from evals.decision_metrics import CaseResult, isolated_validation_failure

    verification_error = report.get("verification_error")
    if report.get("integrity_failed") is not False or unsafe_report(report):
        return False
    if (
        verification_error is not None
        and verification_error != "Knowledge database unavailable (OperationalError)"
    ):
        return False
    rows = report.get("results", [])
    if (
        len(rows) >= report.get("dataset_size", 0)
        and report.get("knowledge_verified") is True
    ):
        return False
    return all(
        row.get("status") == "ok"
        or (
            row.get("status") == "technical_failure"
            and isolated_validation_failure(CaseResult(**row))
        )
        for row in rows
    )


def routing_passed(report):
    from evals.decision_metrics import quality_gate

    return (
        report.get("gate", {}).get("status") == "passed"
        and quality_gate(report["metrics"], complete=True)["status"] == "passed"
    )


def evaluate(label, dataset, dataset_path, sections, configuration):
    from evals.knowledge_snapshot import read_json
    from evals.run_quality_batch import KNOWLEDGE_SHA, report_can_continue

    parent = latest_report(label)
    # At most two automatic recovery retries per invocation; daily exhaustion stops.
    for attempt in range(3):
        check_source()
        if parent:
            old = read_json(parent)
            if unsafe_report(old):
                print(
                    f"{label}: mandatory handoff missed; original report preserved. No automatic retry.",
                    flush=True,
                )
                return parent, False
            prefix = validated_prefix(old, dataset, sections, configuration)
            if report_can_continue(old, dataset, REV, FP):
                passed = routing_passed(old)
                print(
                    f"{label}: complete; routing gate {old['gate']['status']}; no additional model calls",
                    flush=True,
                )
                return parent, passed
            if not (recoverable(old) or interrupted(old)):
                print(
                    f"{label}: non-recoverable or unverified stop; inspect report",
                    flush=True,
                )
                return parent, False
            print(f"{label}: reusing {len(prefix)} verified cases", flush=True)
        if not preflight():
            print("STOP: database or local quota preflight did not pass.", flush=True)
            return parent, False
        target = WORK / f"{label}-{stamp()}.json"
        cmd = [
            sys.executable,
            "-m",
            "evals.run_decision_evals",
            "--live",
            "--all",
            "--include-replies",
            "--include-evidence",
            "--continue-on-validation-failure",
            "--source-revision",
            REV,
            "--knowledge-revision",
            KNOWLEDGE_SHA,
            "--knowledge-snapshot",
            str(SNAPSHOT),
            "--pause-seconds",
            "60",
            "--output",
            str(target),
        ]
        if dataset_path:
            cmd += ["--dataset", str(dataset_path)]
        if parent:
            cmd += ["--resume-from", str(parent)]
        result = subprocess.run(cmd, cwd=ROOT, check=False)
        if not target.is_file() or result.returncode not in (0, 1):
            print(
                "STOP: runner failed unexpectedly; original checkpoint preserved.",
                flush=True,
            )
            return target if target.is_file() else parent, False
        report = read_json(target)
        if unsafe_report(report):
            print(
                f"{label}: mandatory handoff missed; report preserved. No automatic retry.",
                flush=True,
            )
            return target, False
        validated_prefix(report, dataset, sections, configuration)
        if report_can_continue(report, dataset, REV, FP):
            return target, routing_passed(report)
        parent = target
        if not recoverable(report):
            return parent, False
        last = report["results"][-1]
        reason = last.get("error_reason")
        delay = last.get("retry_after_seconds")
        if (
            attempt == 2
            or reason
            not in {
                "quota-storage-timeout",
                "quota-storage-unavailable",
                "admission-timeout",
                "cooldown",
                "rpm",
                "tpm",
            }
            or (delay is not None and delay > 120)
        ):
            return parent, False
        print(
            "Transient deferral recorded. Rechecking database before bounded recovery.",
            flush=True,
        )
        time.sleep(max(120, delay or 0))
    return parent, False


def package(results, ci_run):
    from evals.knowledge_snapshot import read_json, save_new

    summary = {
        "source_revision": REV,
        "source_fingerprint": FP,
        "ci_run": ci_run,
        "release_authorized": False,
        "runs": [],
    }
    for label, path, complete in results:
        entry = {
            "label": label,
            "report": str(path) if path else None,
            "safe_collection_complete": complete,
        }
        if path and path.is_file():
            try:
                report = read_json(path)
                entry.update(metrics=report.get("metrics"), gate=report.get("gate"))
            except (ValueError, OSError):
                entry["report_invalid"] = True
        summary["runs"].append(entry)
    summary["routing_collection_passed"] = len(results) == 2 and all(
        e["safe_collection_complete"] and e.get("gate", {}).get("status") == "passed"
        for e in summary["runs"]
    )
    name = stamp()
    meta = WORK / f"summary-{name}.json"
    save_new(meta, summary)
    archive = WORK / f"synthetic-evaluation-reports-{name}.zip"
    with ZipFile(archive, "x", compression=ZIP_DEFLATED) as z:
        z.write(meta, "summary.json")
        for label, path, _ in results:
            if path and path.is_file():
                z.write(path, f"{label}.json")
        for path in sorted(WORK.glob("regression-*.json")) + sorted(
            WORK.glob("development-*.json")
        ):
            z.write(path, "history/" + path.name)
    archive.chmod(0o600)
    print("Report archive:", archive, flush=True)
    print(
        "Routing is not semantic approval. Autonomous delivery remains disabled.",
        flush=True,
    )
    return 0 if summary["routing_collection_passed"] else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--confirm-synthetic-environment", action="store_true")
    parser.add_argument("--probe-only", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.probe_only:
        try:
            return probe()
        except Exception as exc:
            # Never echo connection strings or customer content.
            print("Read-only probe failed:", type(exc).__name__, flush=True)
            return 2
    from app.config import settings
    from app.production_checks import validate_production_configuration
    from app.release_policy import AUTONOMOUS_DELIVERY_ALLOWED
    from evals.dataset_io import load_dataset
    from evals.knowledge_snapshot import read_json, validate_snapshot
    from evals.run_quality_batch import DATASET_SHA, KNOWLEDGE_SHA, verify_ci

    initialize_candidate()
    check_source()
    if AUTONOMOUS_DELIVERY_ALLOWED:
        raise RecoveryError("Release restriction must remain enabled")
    validate_production_configuration()
    config = settings_configuration(settings)
    snapshot = read_json(SNAPSHOT)
    sections = validate_snapshot(snapshot)
    if snapshot["sha256"] != KNOWLEDGE_SHA:
        raise RecoveryError("Snapshot changed")
    datasets = [
        ("development", load_dataset(DEV), DEV),
        ("regression", load_dataset(), None),
    ]
    for label, dataset, _ in datasets:
        if DATASET_SHA.get(dataset.version) != dataset.sha256:
            raise RecoveryError("Frozen dataset mismatch")
        path = latest_report(label)
        if path and not args.live:
            report = read_json(path)
            if unsafe_report(report):
                print(
                    f"{label}: unsafe routing stop preserved; no automatic retry",
                    flush=True,
                )
            else:
                prefix = validated_prefix(report, dataset, sections, config)
                print(
                    f"{label}: {len(prefix)}/{len(dataset.cases)} verified cases available",
                    flush=True,
                )
    if not args.live:
        print(
            "Offline checkpoint validation only. No model or database requests.",
            flush=True,
        )
        return 0
    if not args.confirm_synthetic_environment:
        parser.error(
            "Confirm synthetic database, stopped poller and available provider quota"
        )
    ci_run = verify_ci(REV)
    WORK.mkdir(mode=0o700, parents=True, exist_ok=True)
    # A process-held advisory lock releases even after abrupt process exit.
    lock = WORK / "recovery.lock"
    fd = os.open(lock, os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(fd, "r+") as handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RecoveryError(
                "Another evaluation is running for this candidate"
            ) from None
        print("Candidate evidence directory:", WORK, flush=True)
        results = []
        for label, dataset, dataset_path in datasets:
            try:
                path, complete = evaluate(
                    label, dataset, dataset_path, sections, config
                )
            except (ValueError, OSError, RecoveryError) as error:
                # Preserve available reports even if checkpoint validation fails.
                # Avoid echoing arbitrary driver/configuration exception details.
                print(
                    f"{label}: evaluation/checkpoint stopped ({type(error).__name__}); evidence preserved",
                    flush=True,
                )
                path, complete = latest_report(label), False
            results.append((label, path, complete))
            if not complete:
                break
        return package(results, ci_run)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        # Expected integrity errors contain no secrets; other exceptions are redacted.
        print(
            "Recovery stopped:",
            type(exc).__name__,
            str(exc) if isinstance(exc, RecoveryError) else "",
            file=sys.stderr,
        )
        raise SystemExit(1) from None
