# AI Customer Support | Reliable AI workflows & evaluation

A production-oriented engineering portfolio for a fictional retail support business. It combines Gmail ingestion, structured AI classification, section-based knowledge retrieval, deterministic business rules, PostgreSQL-backed delivery protection, and reproducible AI quality evaluation.

**Release scope: controlled sandbox demonstration only.** Routing passed on the curated 24-case dataset; strict answer quality failed. Do not enable unattended real-customer email delivery. This is not a claim of enterprise production readiness.

> **Quality V2.3 candidate (pending full locked CI and live verification):** V2.2 passed an eight-case routing diagnostic, but the broader regression and development runs stopped on customer-fact validation. V2.3 removes redundant fact copying, uses customer evidence references and bounded value checks, adds language diagnostics and explicit combined-load personalization, and supports safe diagnostic continuation. The dashboard still replays historical reviewed evidence. See [V2.3 implementation and verification](docs/quality-architecture-v2-3.md).

## Engineering highlights

- Structured classification, answer planning and conditional reply composition with Pydantic AI and Gemini; Python owns the permitted business step and structural validation.
- One read-only PostgreSQL policy snapshot per support request, with deterministic required retrieval and optional read-only tools. Short evidence references resolve to application-owned content identities. Selected precise policies use controlled, source-version-bound responses; other replies use a structured answer-block composer (see [V2.2 design](docs/quality-architecture-v2-2.md)). No vector database or additional agent framework required.
- Bounded retries, quota-aware model fallback, persistent admission reservations, provider cooldown, deadlines and technical deferral.
- Durable event ownership, worker leases, duplicate-processing protection, outbound intent before send, atomic receipt confirmation and positive-evidence reconciliation.
- Offline automated regression, disposable PostgreSQL integration tests in GitHub Actions, and versioned live AI evaluation with captured evidence, resumable checkpoints and human-reviewed quality gates.
- Credential-free evidence dashboard and opt-in loopback operational API with liveness, limited readiness and aggregate state counts. No Gmail or Gemini calls from the API.
- Non-root Docker image, loopback-bound Compose replay, container smoke CI and optional static-only GitHub Pages publication. Normal worker startup is blocked by the checked-in release policy.

## Measured evidence (2026-12-12)

| Metric | Baseline | Candidate |
|---|---:|---:|
| Completed cases | 24/24 | 24/24 |
| Section accuracy | 100% | 100% |
| Action accuracy | 95.83% | 95.83% |
| Required escalation recall | 16/16 | 16/16 |
| Cases passing all six review dimensions | 14/24 (58.33%) | 20/24 (83.33%) |
| P95 workflow latency | 32.44 s | 21.70 s |
| Strict answer-quality gate | Failed | Failed |

Local regression before the operations patch: **509 passed, 40 skipped**, no failures. Candidate-revision CI succeeded (GitHub Actions runs `48970241050` and `48990961165`). The subsequently verified dashboard/deployment revision `75ea7e416fbaa21db9eb34f7b220c031145bf470` had **523 passed, 41 skipped**, and all three CI jobs succeeded (run `48997731142`). Those are historical results, not verification of this quality candidate. Record final release-revision verification in the GitHub release notes using the [release checklist](docs/demo-and-release.md); do not attribute historical results to newer revisions.

The candidate improved reviewed case quality by 25 percentage points, but correctness, groundedness and completeness regressed slightly. Four known failures remain. These are curated regression results, not estimates of real-world safety. Provider conditions differed between runs. Read the [evaluation report](docs/evaluation-report.md) for provenance, limitations and release decision.

## Architecture

```mermaid
flowchart LR
    G[Gmail] --> P[Sequential worker / sandbox runner]
    P --> D[Classification and decision workflow]
    D --> C[Gemini classifier]
    D --> A[Answer planner]
    A --> K[Per-request policy snapshot]
    A --> R[Python plan and business validation]
    R --> W[Conditional reply composer]
    R --> T[Controlled policy renderer]
    T --> F[Contract and final safeguards]
    W --> F
    F --> R
    R --> P
    P --> L[Durable delivery ledger]
    L --> G
    L --> DB[(PostgreSQL / Supabase)]
    K --> DB
    C --> Q[Quota admission and fallback]
    A --> Q
    W --> Q
    Q --> DB
    E[Offline and live evaluation] --> D
    O[FastAPI local operations] --> DB
    U[Browser dashboard] --> O
    E -. sanitized historical evidence .-> U
```

The evaluation runner invokes the decision workflow directly, not the email delivery pipeline. The ordinary worker startup is blocked for the controlled release; the explicitly selected sandbox runner remains available. See [architecture and delivery state](docs/architecture.md) and [architecture decisions](docs/architecture-decisions.md).

## Stack and repository map

Python 3.13, uv, FastAPI, Pydantic AI, Gemini, Psycopg, PostgreSQL (Supabase or direct), Gmail API, Pytest, Ruff, GitHub Actions.

| Path | Responsibility |
|---|---|
| `app/ai/` | Classifier, support agent, schemas, rules, security signatures, evidence and reliability controls |
| `app/db.py`, `app/pipeline.py`, `app/reconciliation.py` | Persistent processing and delivery lifecycle |
| `app/poller.py`, `app/blocking_io.py`, `app/gmail.py` | Worker, blocking I/O isolation and Gmail integration |
| `app/main.py`, `app/ops.py`, `app/dashboard/` | Credential-free evidence dashboard and opt-in read-only operational API |
| `app/release_policy.py` | Explicit controlled-release worker startup authorization |
| `Dockerfile`, `compose.yaml` | Non-root, loopback-bound replay deployment |
| `app/sandbox_smoke.py` | Explicitly selected synthetic Gmail demonstration |
| `evals/` | Golden data, metrics, live runner, resume validation and offline quality review |
| `tests/`, `.github/workflows/ci.yml` | Offline and PostgreSQL integration verification |
| `supabase/migrations/`, `knowledge_base/` | Seven schema migrations and seed knowledge |

## Try the interactive dashboard — no credentials required

```sh
uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000/dashboard/**. Inspect the actual baseline/candidate comparison, routing matrix, all 24 recorded cases and four defects. This is replay, not live inference. The operations tab cannot access PostgreSQL by default. To view only the static UI without installing application dependencies, use `python3 -m http.server 8000 --bind 127.0.0.1 --directory app/dashboard` and open `http://127.0.0.1:8000/`.

![Recorded evaluation dashboard](docs/assets/dashboard-overview.png)

[Case explorer preview](docs/assets/case-explorer.png) · Images rendered from the historical replay UI.

For Docker and optional public static hosting, see [deployment](docs/deployment.md). For a four-minute interview walkthrough, see [demo and release](docs/demo-and-release.md).

## Quick start: offline engineering verification

From a fresh clone with uv and Python 3.13 available:

```sh
uv sync --locked --dev
# Fake settings only for this offline command block; no real credentials needed.
(
  export GOOGLE_CLIENT_ID=offline GOOGLE_CLIENT_SECRET=offline
  export GOOGLE_REFRESH_TOKEN=offline GOOGLE_API_KEY=offline GEMINI_API_KEY=offline
  export DATABASE_URL=postgresql://ci:ci@127.0.0.1:1/ai_customer_support_test
  export AI_QUOTA_BACKEND=memory AI_RATE_LIMIT_ENABLED=false RUN_DB_INTEGRATION=0
  uv run --locked ruff check app tests evals &&
  uv run --locked ruff format --check app tests evals &&
  uv run --locked python -m pytest -q
)
```

The subshell prevents these fake settings from persisting into your normal terminal. Existing autouse fixtures block live Gemini, Gmail and database access in offline tests. CI uses a disposable PostgreSQL 17 instance, applies migrations in order and rejects skipped integration tests. Never point integration tests at remote Supabase.

## Local operations and controlled demo

Use a dedicated synthetic database and test mailboxes. Copy `.env.example` only for a new environment; never overwrite an existing `.env`. Supply credentials privately, apply the seven migrations once to the isolated database, seed reviewed knowledge and verify quota settings before any live activity. See [operations](docs/portfolio-operations.md) for exact setup, endpoint semantics and troubleshooting. Opt in to database operations only when the configured database is synthetic. The live API is unauthenticated; keep it loopback-only.

```sh
PORTFOLIO_LIVE_OPS=1 uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 8000
```

In another terminal: `curl -i http://127.0.0.1:8000/health/live`, `curl -i http://127.0.0.1:8000/health/ready`, `curl -i http://127.0.0.1:8000/ops/summary`. Interactive API docs: `http://127.0.0.1:8000/docs`.

For a single authorized synthetic email demonstration, follow [demo and release](docs/demo-and-release.md) and [worker execution](docs/worker-execution.md). Do not run the general poller, playground scripts or `scripts/gmail_check.py` (the latter sends mail). The dashboard in `app/dashboard/` is a new dependency-free UI. Its public replay may be shared after reviewing the sanitized files; never publish the live operations API or its credentials.

## Evaluation and engineering documentation

- [Evaluation report and release decision](docs/evaluation-report.md)
- [Architecture, data model and delivery lifecycle](docs/architecture.md)
- [Architecture decision records](docs/architecture-decisions.md)
- [Operations, readiness and troubleshooting](docs/portfolio-operations.md)
- [Containerized deployment and static hosting](docs/deployment.md)
- [Bounded answer-quality remediation plan](docs/quality-remediation.md) and [V2.1 experiment](docs/quality-architecture-v2-1.md)
- [Controlled demo and release checklist](docs/demo-and-release.md)
- [AI reliability](docs/ai-reliability.md), [delivery reliability](docs/email-delivery-reliability.md), [worker execution](docs/worker-execution.md)
- [Routing evaluation](docs/ai-evaluation.md), [reply review](docs/reply-quality-evaluation.md), [resume mechanics](docs/evaluation-resume.md), [security safeguards](docs/ai-security.md)

Historical implementation documents retain earlier milestone context; this README and the evaluation report specify the current release scope. No guarantee of exactly-once email delivery, comprehensive prompt-injection protection, real-world AI accuracy or provider availability. No real customer records, credentials, raw logs or private evaluation artifacts belong in a public repository.
