# Step 4C: Worker execution and controlled delivery verification

## Supported topology and guarantees

Use one sequential poller process. `app/blocking_io.py` runs synchronous email I/O on a dedicated single-thread executor. Gmail construction, network calls, reconciliation items and resource cleanup use that thread. The event loop can process timers and cancellation while a blocking call runs. This does not add email concurrency or promise lower per-email latency. The SDK's asynchronous AI workflow and its existing quota controller remain unchanged; synchronous knowledge-base database tools also benefit from the database session limits below.

Cancellation is delayed until the submitted synchronous operation settles; the cancellation is then propagated. This prevents transport cleanup racing an in-flight Gmail call. Cancellation during a send may discard a successful receipt; the durable delivery intent is recovered after lease expiry and only positive Gmail evidence may confirm it. Cancellation before delivery authorization permits ordinary lease recovery. There is no automatic resend of uncertain sends. A forced process kill cannot run cleanup, so durable recovery remains essential. Reconciliation stops between maintenance items (the remainder of an already scheduled batch becomes eligible after its existing five-minute interval). SIGTERM is handled cooperatively on macOS/Linux. Python's asyncio runner handles SIGINT. Use a supervisor with a finite shutdown grace period and monitor unresolved reviews before any restart or manual handling; supervisor configuration belongs to Step 6.

## Timeout policy

- Gmail: existing 30-second socket timeout and disabled explicit SDK request replay/retries; not a whole-operation deadline. Full inbox pagination and OAuth can involve several operations.
- Synchronous PostgreSQL: connect timeout 5 seconds, statement timeout 15 seconds, lock timeout 5 seconds (configurable). Session limits are applied through a parameterized `set_config` query on each new connection. Failed initialization closes the connection. This adds a round trip per connection, but avoids relying on forwarded startup options.
- Use a direct PostgreSQL connection or Supabase session pooler (5432); the transaction pooler (6543) is incompatible with these session-level guarantees. The code rejects ordinary Supabase transaction-pooler URLs. Verify the actual endpoint in your dashboard; the URL check is not a general pooler-detection mechanism. No server-wide configuration is modified.
- Existing asynchronous quota-store deadlines and AI workflow deadlines are preserved. These limits do not constitute a strict end-to-end deadline for synchronous I/O: DNS, session initialization, network failure and multiple statements may extend duration. A Python thread cannot be safely force-killed. Recovery from a truly wedged process requires an external supervisor; don't wrap a send in an asyncio timeout and assume the send stopped.

## Verify database session settings (read-only after connection initialization)

```bash
uv run python - <<'PY'
from app import db
with db.connect() as conn:
    for setting in ('statement_timeout', 'lock_timeout'):
        print(setting, conn.execute('SHOW ' + setting).fetchone()[setting])
PY
```

Expected defaults: `15s`, `5s`. If settings differ, stop and verify the database endpoint and config. No remote migration is needed for Step 4C; all seven prior migrations must already be present.

## Controlled Gmail smoke test

Stop every normal poller. Use dedicated test-only Gmail OAuth credentials, a second mailbox you own and an isolated/synthetic-only database with all seven migrations and seeded knowledge base. Do not use real customer conversations or start the general inbox poller. The environment must already have verified provider quotas and a working PostgreSQL quota backend. `app.sandbox_smoke` verifies the Gmail account before label creation, checks the selected incoming ID, checks all thread participants and the sandbox subject, validates the actual outgoing MIME recipients, and refuses existing events for send modes. The runner never scans or processes the inbox. It permits at most one explicit send call per invocation; Gmail acceptance does not establish recipient delivery or reading.

1. Send a new synthetic email from the second mailbox to the support test mailbox with subject `[AI-SANDBOX] normal-001` and body `My inflatable paddle board loses pressure overnight. What should I do?`. Retrieve its Gmail API message ID with a narrowly scoped Gmail messages.list query or inspect it in the existing developer tooling; use the API ID, not the RFC Message-ID or thread ID. Use only one exact matched message.
2. Run `uv run python -m app.sandbox_smoke --account SUPPORT_TEST_ADDRESS --recipient SECOND_TEST_ADDRESS --message-id INCOMING_API_ID --mode normal --confirm-sandbox`.
3. Verify the recipient mailbox contains one reply; output should show `processed`, outbound identity recorded, receipt recorded and labels applied. Do not reset the event. Use fresh incoming messages for subsequent send tests.
4. Send a separate synthetic email with a new subject `[AI-SANDBOX] lost-002`. Run the same command with its new incoming API ID and `--mode lost-receipt`. This deliberately sends ONE real email to your second test mailbox and raises an exception after Gmail returns successfully, before the pipeline gets the receipt. Expected database state is `review`, outbound identity present, receipt absent, labels not applied. It simulates lost receipt, not an actual process crash or network failure.
5. Check the second mailbox contains the one reply. Run the command again with the same lost-002 API ID and `--mode reconcile`. This performs a scoped positive-evidence lookup and confirmation/label repair, never a send. Expected state is `processed` with receipt and labels, still only one reply. If evidence is absent or inconsistent, stop; do not resend, reset or manually fabricate a receipt. If label repair fails after confirmation, the original delivery remains processed and pending label repair; investigate with existing maintenance mechanisms.
6. Record outputs privately (no keys, database URLs or real customer content in GitHub). Stop the test worker. Only merge after local tests, isolated CI and controlled smoke tests pass. General production polling stays disabled pending AI quality and deployment hardening.

These tests exercise the actual Gmail API and consume a small but variable number of model calls for normal and lost-receipt modes. Reconcile mode does not call the AI agent. Do not repeat send modes on failure; inspect the durable event first.

## Limits and future work

No claim of exactly-once delivery, hard wall-clock send deadline, or safe multi-worker execution is made. Legacy uncertain deliveries remain manual review. Real customer enablement requires AI safety evaluation, secure deployment, monitoring, backup recovery and verified configuration. A full mailbox scan can be slow for large backlogs; incremental Gmail history discovery and larger worker topology are future scale-driven improvements, not required for the current portfolio workload.
