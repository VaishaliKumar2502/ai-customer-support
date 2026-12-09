# AI reliability — Step 3 validation record

## Architecture

The poller handles one email workflow at a time per process. PostgreSQL stores
shared quota reservations, a namespace policy and per-model cooldown state.
Quota is reserved before each admitted provider attempt; uncertain failed
requests retain their reservations. Bounded retries, quota-aware fallback and
workflow deadlines preserve the ability to defer work. The database-backed
admission path fails closed when storage cannot verify quota.

## Observed smoke-test evidence (2026-12-09)

User-supplied logs from synthetic requests to `gemini-3.5-flash-lite`:

| Operation | Estimate in usage log | Reported input tokens | Ratio |
| --- | ---: | ---: | ---: |
| Standalone classifier | 12524 | 984 | 12.728 |
| Workflow classifier | 12532 | 986 | 12.710 |
| Support request before tools | 20246 | 1663 | 12.174 |
| Successful support request after tools | 35205 | 2788 | 12.627 |

The classifier completed in 3.66 seconds. The full synthetic workflow completed
in 16.71 seconds, including a real HTTP 503 and one successful retry. The tool
calls retrieved the brand, escalation and paddle-board sections. No Gmail
message was sent by these smoke tests. Local regression: 355 passed, 31 skipped
(integration tests intentionally excluded locally). The user reported that
integration CI passed before the live checks.

## Calibration decision

Keep the current conservative byte-based estimator until a more representative
sample supports a change. The usage hook currently recomputes the estimate;
its value can differ slightly from the reservation. Successful response usage
is not available for every failed attempt. Do not infer provider billing or
refund reservations from these logs. Collect synthetic samples across models,
request shapes, tool calls, languages and long threads before changing the
formula. Run `uv run python scripts/summarize_token_usage.py /path/to/smoke.log`
for an offline summary. Store raw logs outside Git, especially if sensitive.

## Activation and recovery checklist

- Verify actual Gemini project and model quotas, free-tier eligibility, and
  any shared aggregate restrictions. Application settings are not provider
  allowances. The validator's ceilings are local safeguards, not live limits.
- Verify migration history, including `20261209090000`, and a restorable backup.
- Keep a consistent namespace and policy across workers. To change policy,
  stop all workers and coordinate the stored policy and environment settings;
  never delete reservation history merely to obtain capacity.
- Keep live Gmail delivery stopped during synthetic AI tests.
- Use disposable local PostgreSQL in CI; never weaken test isolation to run
  integration tests against the remote application database.
- If quota storage fails, pause/defer processing rather than silently switching
  to memory and bypassing shared limits.

## Remaining limitations

These observations do not establish statistically representative latency,
provider-wide quota compliance, fallback success against live Gemini, AI answer
quality, or end-to-end delivery correctness. The estimator is conservative for
these four samples but is not a proven upper bound. Same-provider fallback
may share failure modes. A full general-purpose circuit breaker is not
implemented. Delivery reconciliation, adversarial evaluations, readiness,
backup restoration exercises and deployment verification remain separate work.
