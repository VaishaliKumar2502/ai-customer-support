# Controlled portfolio operations

## Safety boundary

The strict answer-quality gate failed. The normal `app.poller` worker startup is explicitly blocked in this release. Do not run playground scripts or `scripts/gmail_check.py` (the latter sends email). The checked-in guard does not replace authentication or prevent arbitrary Python calls. Use only the explicit synthetic smoke runner when authorized. No new Python dependencies or database migrations are introduced.

## Two distinct operating modes

**Replay mode (default, no credentials needed):**

```sh
uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000/dashboard/`. Liveness is 200. Readiness and operations summary intentionally return 503 with `status: disabled`. The dashboard does not report fake live counts. The historical evaluation remains visible even if the database is offline.

**Local operations mode (explicit opt-in):**

1. Preserve the existing `.env`. Use only a dedicated synthetic database and test Gmail credentials, configured privately. Never commit secrets. Use the Supabase session pooler (5432) or direct connection, not transaction pooler 6543. Do not reset the database or replay applied migrations. CI applies all seven migrations to a disposable PostgreSQL service.
2. Seed reviewed knowledge only if required in the intended synthetic database; `uv run --locked python -m scripts.seed_knowledge_base` writes records. Verify the target first. Do not seed during a live evaluation.
3. Existing `validate_production_configuration()` requires enabled rate limiting and persistent quota storage, among other checks. Keep the already verified namespace/budgets unchanged unless coordinating a deliberate policy update. Historical candidate budgets: 8 RPM, 200,000 TPM, 200 RPD. They are application limits, not guaranteed provider quotas.
4. Stop the replay server, then start:

```sh
PORTFOLIO_LIVE_OPS=1 uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 8000
```

In another terminal:

```sh
curl -i --max-time 10 http://127.0.0.1:8000/health/live
curl -i --max-time 60 http://127.0.0.1:8000/health/ready
curl -i --max-time 60 http://127.0.0.1:8000/ops/summary
```

Open the dashboard's **Live operations** tab and click **Refresh live status**. Swagger UI is at `/docs`. No polling or model calls occur. This is a read-only, unauthenticated operator interface: bind only to `127.0.0.1`, never expose it publicly. A trusted-host check in live mode is additional defense, not authentication. The client timeout bounds curl, not total server execution. Stop the API with Ctrl+C.

## Endpoint semantics

| Endpoint | HTTP 200 | Failure interpretation |
|---|---|---|
| `/`, `/health`, `/health/live` | API responds; no dependency checks | Network/process/startup issue if unreachable |
| `/health/ready` | Configuration validator, required table existence, selected delivery columns and nonempty knowledge sections passed | 503: disabled in replay or checked dependency/configuration failed |
| `/ops/summary` | Read-only event and ticket aggregate queries succeeded | 503: disabled in replay or query unavailable; never assume zero work |
| `/portfolio/mode` | Current API mode and normal worker release authorization | Not evidence of live model quality |

Readiness is not Gmail/Gemini health, credential validation against providers, verification of all migrations, actual quota policy compatibility, security approval or AI quality approval. Both probes use explicit read-only transactions. `db.connect()` initializes session statement/lock timeouts before the transaction; it does not modify business records. Connection, statement and lock limits are not a hard wall-clock end-to-end timeout.

Event counts: `total`, `processing`, `processed`, `skipped`, `failed`, `deferred`, `review`, `due_deferred`, `expired_leases`, `open_reviews`, `pending_delivery_labels`. `expired_leases` includes processing events with missing or elapsed leases, consistent with recovery logic. `open_reviews` counts all review-status events without a manual delivery closure timestamp, including retry-budget and legacy cases; it is not limited to uncertain sends. `pending_delivery_labels` counts processed events with an outbound intent and missing label timestamp, aligned with recovery discovery. `review` includes manually closed review records. `processed` is an application state, not proof of recipient delivery. Ticket counts: `total`, `open`, `answered`, `escalated`.

Counts are aggregate observations across the configured database, not time-series rates, not service-level objectives, and not proof that individual customer issues have been resolved. The two SQL queries may observe different committed moments under the default isolation level. No message text, email addresses or identifiers are returned. Avoid frequent polling against a small remote database.

## Troubleshooting

| Symptom / log | Meaning | Safe next action |
|---|---|---|
| Connection refused | API unavailable or wrong port | Check local Uvicorn terminal, port and binding. Do not start the poller. |
| Liveness 200, readiness 503 | Configuration or database dependency check failed | Check `readiness_failed error_type=...`. Verify connection, config, migrations and knowledge using the read-only diagnostic below. |
| Summary 503 | Aggregate query failed | Check `ops_summary_failed error_type=...`; investigate network/schema/permissions, not zero counts. |
| `QuotaDeferred`, `ai_quota_chain_deferred`, or `ai_workflow_timeout` | Admission or bounded workflow did not complete | Inspect structured reason, provider quota and persistent quota DB. Do not delete reservations, switch to memory or blindly retry. |
| `ai_attempt` with 503 or 429 | Provider error or rate limit | Use logged attempt/fallback outcomes and existing deferral policy; inspect provider status. |
| `ai_security_block` | A narrow input/output signature matched | Review actual synthetic input and false positives/negatives. Not a universal attack detector. |
| `expired_leases > 0` | Processing ownership missing or expired | Investigate durable event state with workers stopped. Do not reset events or send again. |
| `open_reviews > 0` | Unresolved review work | Distinguish uncertain delivery, legacy records and retry exhaustion; use existing positive-evidence/manual handling procedures. |
| `pending_delivery_labels > 0` | Label repair outstanding | Inspect recorded receipt and recovery; label failure alone is not a reason to send again. |
| HTTP success but poor generated answer | Transport success does not prove semantic quality | Refer to the offline human-reviewed quality gate. |

### Read-only diagnostics (only when readiness fails)

Run from the project root with the intended sandbox configuration. This prints only generic results and exception classes, not connection details.

```sh
uv run --locked python - <<'PY'
from app import db, ops
from app.production_checks import validate_production_configuration

try:
    validate_production_configuration()
    print('Configuration: OK')
    with db.connect() as conn, conn.transaction():
        conn.execute('SET TRANSACTION READ ONLY')
        print('Database connection: OK')
        rows = conn.execute(
            "SELECT name, to_regclass('public.' || name) IS NOT NULL AS present "
            "FROM unnest(%s::text[]) AS required(name)",
            (list(ops.REQUIRED_TABLES),),
        ).fetchall()
        print('Missing tables:', [r['name'] for r in rows if not r['present']])
        if all(r['present'] for r in rows):
            rows = conn.execute(
                "SELECT DISTINCT section FROM public.knowledge_base "
                "WHERE btrim(content) <> ''"
            ).fetchall()
            print('Missing knowledge sections:', sorted(
                ops.REQUIRED_SECTIONS - {r['section'] for r in rows}
            ))
    ops.verify_readiness()
    print('Readiness: OK')
except Exception as error:
    print('Diagnostic failed:', type(error).__name__)
    raise SystemExit(1)
PY
```

Review database migration history in the intended Supabase project; do not apply or reset blindly. Consult [worker execution](worker-execution.md) for lease recovery and [AI reliability](ai-reliability.md) for quotas. Keep logs and actual customer content private. No customer automation is enabled by the operational API.
