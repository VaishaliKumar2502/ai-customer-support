"""Summarize token telemetry from a local, synthetic smoke-test log.

No application imports, credentials, network requests or database writes.
Telemetry estimates are recalculated after responses; admission totals are
reported separately, not matched to individual responses.
"""

import argparse
import json
import re
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path
from statistics import median

_USAGE = re.compile(
    r"\bai_token_usage model=(\S+) estimated_input_tokens=(\d+) "
    r"actual_input_tokens=(\d+)\b"
)
_ADMISSION = re.compile(r"\bai_quota_admitted model=(\S+) input_tokens=(\d+)\b")


def summarize(lines: Iterable[str]) -> dict:
    usage = defaultdict(list)
    admissions = defaultdict(list)
    for line in lines:
        match = _USAGE.search(line)
        if match:
            model, estimated, actual = match.groups()
            if int(estimated) > 0 and int(actual) > 0:
                usage[model].append((int(estimated), int(actual)))
        match = _ADMISSION.search(line)
        if match:
            model, tokens = match.groups()
            admissions[model].append(int(tokens))

    report = {}
    for model in sorted(usage.keys() | admissions.keys()):
        samples = usage[model]
        reserved = admissions[model]
        ratios = [estimated / actual for estimated, actual in samples]
        report[model] = {
            "admitted_attempts_in_log": len(reserved),
            "total_reserved_input_tokens_in_log": sum(reserved),
            "usage_samples": len(samples),
            "estimated_input_tokens_in_usage_samples": sum(e for e, _ in samples),
            "reported_input_tokens_in_usage_samples": sum(a for _, a in samples),
            "underestimated_samples": sum(e < a for e, a in samples),
            "min_ratio": round(min(ratios), 3) if ratios else None,
            "median_ratio": round(median(ratios), 3) if ratios else None,
            "max_ratio": round(max(ratios), 3) if ratios else None,
        }
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path, help="Local synthetic test log")
    args = parser.parse_args()
    with args.log.open(encoding="utf-8") as handle:
        report = summarize(handle)
    if not report:
        parser.exit(1, "No quota admission or token usage events found.\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
