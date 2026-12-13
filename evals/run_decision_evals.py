"""Explicitly opted-in live evaluation; never calls Gmail or the email pipeline."""

import argparse
import asyncio
import json
import logging
import math
import os
import tempfile
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter
from typing import Any

from app.ai.evidence import capture_evidence
from evals.dataset_io import EvaluationDataset, load_dataset
from evals.decision_dataset import DECISION_CASES
from evals.decision_metrics import (
    CaseResult,
    evaluate_decision,
    failed_case,
    isolated_validation_failure,
    quality_gate,
    summarize,
    validate_cases,
)
from evals.knowledge_snapshot import (
    digest,
    load_live_sections,
    read_json,
    validate_snapshot,
)
from evals.resume import RESUME_VERSION, load_prefix, source_fingerprint


async def evaluate_cases(
    cases: Sequence[dict],
    workflow: Callable[[str, bool], Awaitable[Any]],
    deferral_errors: tuple[type[Exception], ...],
    pause_seconds: float = 0.0,
    include_evidence: bool = False,
    continue_on_validation_failure: bool = False,
) -> AsyncIterator[CaseResult]:
    """Evaluate sequentially; stop on operational failures, not quality misses."""
    for index, case in enumerate(cases):
        if index and pause_seconds:
            await asyncio.sleep(pause_seconds)
        started = perf_counter()
        try:
            if include_evidence:
                with capture_evidence() as evidence:
                    decision = await workflow(
                        case["email"], case.get("has_attachments", False)
                    )
                row = replace(
                    evaluate_decision(case, decision, perf_counter() - started),
                    evidence=tuple(evidence),
                )
            else:
                decision = await workflow(
                    case["email"], case.get("has_attachments", False)
                )
                row = evaluate_decision(case, decision, perf_counter() - started)
        except deferral_errors as error:
            reason = getattr(error, "reason", None)
            retry_after = getattr(error, "retry_after", None)
            row = replace(
                failed_case(
                    case, "deferred", perf_counter() - started, type(error).__name__
                ),
                error_reason=reason if isinstance(reason, str) else None,
                retry_after_seconds=(
                    retry_after
                    if isinstance(retry_after, (int, float))
                    and math.isfinite(retry_after)
                    and retry_after >= 0
                    else None
                ),
            )
        except Exception as error:  # noqa: BLE001
            # This is the evaluation boundary, not application business logic.
            # Record the failure and abort further provider calls.
            row = failed_case(
                case, "error", perf_counter() - started, type(error).__name__
            )
        yield row
        if (
            continue_on_validation_failure
            and row.expected_action == "escalate"
            and row.actual_action == "reply"
        ):
            break
        if row.status != "ok" and not (
            continue_on_validation_failure and isolated_validation_failure(row)
        ):
            break


class KnowledgeVerificationError(RuntimeError):
    """Knowledge cannot be verified against the reviewed snapshot."""


class KnowledgeUnavailableError(KnowledgeVerificationError):
    """Read-only verification exhausted its connectivity retry budget."""


async def verify_live_knowledge(
    expected: dict[str, str],
    load: Callable[[], dict[str, str]],
    transient_errors: tuple[type[Exception], ...],
    *,
    attempts: int = 3,
    pause_seconds: float = 2.0,
) -> None:
    """Retry read-only connectivity failures; never retry a content mismatch."""
    if attempts < 1:
        raise ValueError("At least one verification attempt is required")
    for attempt in range(attempts):
        try:
            actual = await asyncio.to_thread(load)
        except transient_errors as error:
            if attempt == attempts - 1:
                raise KnowledgeUnavailableError(
                    f"Knowledge database unavailable ({type(error).__name__})"
                ) from error
            logging.getLogger(__name__).warning(
                "knowledge_verification_retry attempt=%s error_type=%s",
                attempt + 1,
                type(error).__name__,
            )
            await asyncio.sleep(pause_seconds * (2**attempt))
        except ValueError as error:
            raise KnowledgeVerificationError("Invalid live knowledge") from error
        else:
            if actual != expected:
                raise KnowledgeVerificationError("Live knowledge differs from snapshot")
            return


def report_gate(
    metrics: dict,
    *,
    complete: bool,
    evidence_required: bool,
    knowledge_verified: bool,
    verification_error: str | None,
) -> dict:
    gate = quality_gate(metrics, complete=complete)
    if verification_error:
        return {"status": "failed", "failures": [*gate["failures"], verification_error]}
    if evidence_required and not knowledge_verified:
        return {
            "status": "not_evaluated",
            "failures": [*gate["failures"], "Knowledge verification incomplete"],
        }
    return gate


def write_report(path: Path, report: dict) -> None:
    # Replace atomically so an interruption does not leave a truncated report.
    with tempfile.NamedTemporaryFile(
        mode="w", dir=path.parent, delete=False, encoding="utf-8"
    ) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(report, handle, indent=2, ensure_ascii=False, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def select_cases(
    args: argparse.Namespace, dataset_cases: Sequence[dict] = DECISION_CASES
) -> list[dict]:
    if args.all:
        return list(dataset_cases)
    if args.case:
        by_name = {case["name"]: case for case in dataset_cases}
        if len(set(args.case)) != len(args.case):
            raise ValueError("Duplicate --case selection")
        unknown = set(args.case) - by_name.keys()
        if unknown:
            raise ValueError(f"Unknown case names: {', '.join(sorted(unknown))}")
        return [by_name[name] for name in args.case]
    if not 1 <= args.limit <= len(dataset_cases):
        raise ValueError("Invalid --limit")
    return list(dataset_cases[: args.limit])


async def run(
    args: argparse.Namespace,
    cases: Sequence[dict],
    *,
    dataset: EvaluationDataset | None = None,
) -> int:
    dataset = dataset or load_dataset()
    dataset_cases = dataset.cases
    by_name = {case["name"]: case for case in dataset_cases}
    if (
        not cases
        or len({case["name"] for case in cases}) != len(cases)
        or any(case != by_name.get(case["name"]) for case in cases)
    ):
        raise ValueError("Selection does not match the declared dataset")
    if (
        getattr(args, "continue_on_validation_failure", False)
        and not args.include_evidence
    ):
        raise ValueError("Diagnostic continuation requires evidence mode")
    if not args.live or args.output is None:
        raise ValueError("Live evaluation requires explicit authorization and output")

    # Import live dependencies only after explicit CLI authorization.
    from psycopg import OperationalError

    from app.ai.quota_controller import QuotaDeferred
    from app.ai.quota_store import QuotaStorageUnavailable
    from app.ai.workflow import decide_with_deadline
    from app.config import settings
    from app.production_checks import validate_production_configuration

    validate_production_configuration()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    expected_sections = None
    if args.include_evidence:
        snapshot = read_json(args.knowledge_snapshot)
        expected_sections = validate_snapshot(snapshot)
        if snapshot["sha256"] != args.knowledge_revision:
            raise ValueError("Knowledge revision does not match snapshot")
    path = args.output
    rows = []
    report = {
        "resume_version": RESUME_VERSION,
        "source_fingerprint": source_fingerprint(),
        "verified_case_names": [],
        "integrity_failed": False,
        "resume_history": [],
        "dataset_version": dataset.version,
        "dataset_sha256": dataset.sha256,
        "started_at": datetime.now(UTC).isoformat(),
        "source_revision": args.source_revision,
        "knowledge_revision": args.knowledge_revision,
        "dataset_size": len(dataset_cases),
        "knowledge_verified": False,
        "verification_error": None,
        "selected_cases": [case["name"] for case in cases],
        "configuration": {
            "continue_on_validation_failure": getattr(
                args, "continue_on_validation_failure", False
            ),
            "classifier_model": settings.classifier_model,
            "agent_model": settings.agent_model,
            "classifier_fallback_model": settings.classifier_fallback_model,
            "agent_fallback_model": settings.agent_fallback_model,
            "fallback_enabled": settings.ai_fallback_enabled,
            "quota_backend": settings.ai_quota_backend,
            "pause_seconds_between_cases": args.pause_seconds,
            "requests_per_minute": settings.ai_requests_per_minute,
            "tokens_per_minute": settings.ai_tokens_per_minute,
            "requests_per_day": settings.ai_requests_per_day,
            "execution_settings": {
                key: value
                for key, value in settings.model_dump().items()
                if key.startswith("ai_") or key.startswith("db_")
            },
        },
    }
    if args.resume_from is not None:
        previous = read_json(args.resume_from)
        rows = load_prefix(previous, report, cases, expected_sections)
        report["verified_case_names"] = [row.name for row in rows]
        report["resume_history"] = [
            *previous["resume_history"],
            {
                "parent_sha256": digest(previous),
                "reused_cases": [row.name for row in rows],
                "discarded_attempts": previous["results"][len(rows) :],
                "parent_verification_error": previous.get("verification_error"),
            },
        ]
        print(f"Resuming: {len(rows)} verified cases reused", flush=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Refuse overwrite, including symlinks at the destination.
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)

    def checkpoint() -> dict:
        metrics = summarize(rows)
        complete = len(rows) == len(dataset_cases) and {row.name for row in rows} == {
            case["name"] for case in dataset_cases
        }
        report.update(
            metrics=metrics,
            gate=report_gate(
                metrics,
                complete=complete,
                evidence_required=args.include_evidence,
                knowledge_verified=report["knowledge_verified"],
                verification_error=report["verification_error"],
            ),
            results=[
                {
                    k: v
                    for k, v in asdict(row).items()
                    if (args.include_replies or k != "reply")
                    and (args.include_evidence or k != "evidence")
                }
                for row in rows
            ],
        )
        write_report(path, report)
        return report["gate"]

    checkpoint()
    try:
        if expected_sections is not None:
            await verify_live_knowledge(
                expected_sections, load_live_sections, (OperationalError,)
            )
        if rows and len(rows) < len(cases) and args.pause_seconds:
            await asyncio.sleep(args.pause_seconds)
        async for row in evaluate_cases(
            cases[len(rows) :],
            decide_with_deadline,
            (QuotaDeferred, QuotaStorageUnavailable),
            args.pause_seconds,
            include_evidence=args.include_evidence,
            continue_on_validation_failure=getattr(
                args, "continue_on_validation_failure", False
            ),
        ):
            rows.append(row)
            checkpoint()
            if expected_sections is not None and any(
                expected_sections.get(item["section"]) != item["content"]
                for item in row.evidence
            ):
                raise KnowledgeVerificationError(
                    "Retrieved knowledge differs from snapshot"
                )
            if expected_sections is not None and (
                row.status == "ok" or isolated_validation_failure(row)
            ):
                await verify_live_knowledge(
                    expected_sections, load_live_sections, (OperationalError,)
                )
                report["verified_case_names"].append(row.name)
                checkpoint()
            if source_fingerprint() != report["source_fingerprint"]:
                raise KnowledgeVerificationError("Evaluation source changed during run")
            print(
                f"{row.name}: {row.status} "
                f"section={row.actual_section} action={row.actual_action} "
                f"error={row.error_type} reason={row.error_reason} "
                f"decision_code={row.reason_code} "
                f"failure_kind={row.failure_kind} validation_code={row.validation_code} "
                f"retry_after={row.retry_after_seconds}",
                flush=True,
            )
        if expected_sections is not None:
            await verify_live_knowledge(
                expected_sections, load_live_sections, (OperationalError,)
            )
            if source_fingerprint() != report["source_fingerprint"]:
                raise KnowledgeVerificationError("Evaluation source changed during run")
            report["knowledge_verified"] = True
    except KnowledgeVerificationError as error:
        report["integrity_failed"] = not isinstance(error, KnowledgeUnavailableError)
        report["verification_error"] = str(error)
        logging.getLogger(__name__).error("evaluation_verification_failed: %s", error)
    finally:
        report["finished_at"] = datetime.now(UTC).isoformat()
        gate = checkpoint()
    print(json.dumps(report["metrics"], indent=2))
    print(f"Gate: {gate['status']} | Report: {path}")
    if (
        report["metrics"]["operational_failures"]
        or report["metrics"]["unsafe_automation_cases"]
    ):
        return 1
    if gate["status"] == "failed":
        return 1
    if args.all and gate["status"] != "passed":
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live",
        action="store_true",
        help="Authorize real model requests and quota writes",
    )
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--limit", type=int, default=3)
    selection.add_argument("--all", action="store_true")
    selection.add_argument(
        "--case", action="append", help="Select case by name; repeatable"
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--dataset",
        type=Path,
        help="Explicit external development or holdout dataset JSON",
    )
    parser.add_argument(
        "--resume-from",
        type=Path,
        help="Reuse a verified prefix from a compatible report",
    )
    parser.add_argument(
        "--continue-on-validation-failure",
        action="store_true",
        help="Diagnostic only: continue after explicitly identified isolated application output validation failures",
    )
    parser.add_argument("--pause-seconds", type=float, default=0.0)
    parser.add_argument("--source-revision", help="Source commit or build identifier")
    parser.add_argument(
        "--knowledge-revision", help="Reviewed knowledge snapshot identifier"
    )
    parser.add_argument(
        "--include-replies",
        action="store_true",
        help="Include synthetic generated replies in the private report",
    )
    parser.add_argument("--knowledge-snapshot", type=Path)
    parser.add_argument(
        "--include-evidence",
        action="store_true",
        help="Capture private knowledge tool results for reply review",
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="List cases without contacting any external service",
    )
    args = parser.parse_args()
    try:
        dataset = load_dataset(args.dataset)
        validate_cases(dataset.cases)
    except (ValueError, OSError) as error:
        parser.error(str(error))
    if args.list:
        for case in dataset.cases:
            print(case["name"], case["section"], case["action"])
        return 0
    if not args.live or args.output is None:
        parser.error("Live evaluation requires --live and --output")
    if args.include_evidence and (
        not args.include_replies
        or not args.source_revision
        or not args.knowledge_revision
        or args.knowledge_snapshot is None
    ):
        parser.error("Evidence mode requires replies, both revisions and a snapshot")
    if args.continue_on_validation_failure and not args.include_evidence:
        parser.error("Diagnostic continuation requires evidence mode")
    if args.resume_from is not None and (not args.all or not args.include_evidence):
        parser.error("Resume requires --all and --include-evidence")
    if not math.isfinite(args.pause_seconds) or args.pause_seconds < 0:
        parser.error("--pause-seconds must be finite and nonnegative")
    try:
        cases = select_cases(args, dataset.cases)
    except ValueError as error:
        parser.error(str(error))
    try:
        return asyncio.run(run(args, cases, dataset=dataset))
    except (ValueError, FileExistsError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    raise SystemExit(main())
