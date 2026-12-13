# AI Customer Support — Reliable LLM workflows & evaluation

**A production-oriented, human-assisted AI support system for a fictional retailer.** It turns incoming support email into a grounded reply or a human handoff, with explicit business-policy checks, persistent processing state, model-failure recovery and reproducible quality evaluation.

Python 3.13 · Pydantic AI · Gemini · PostgreSQL / Supabase · Gmail API · FastAPI · Pytest · Docker · GitHub Actions

[Dashboard (GitHub Pages, after deployment)](https://vaishalikumar2502.github.io/ai-customer-support/) · [Run locally](#try-the-dashboard-without-credentials) · [Architecture](docs/architecture.md) · [Evidence & release scope](docs/portfolio-release.md) · [CI](https://github.com/VaishaliKumar2502/ai-customer-support/actions/workflows/ci.yml)

> **Release scope:** controlled portfolio demonstration. Unattended real-customer delivery is disabled in code. Engineering verification and routing evaluations are not commercial production approval.

## Results at a glance

| Engineering evidence | Observed result | Evaluated source |
|---|---|---|
| Local automated regression | **804 passed**, 41 skipped | [`098dfb2`](https://github.com/VaishaliKumar2502/ai-customer-support/commit/098dfb236422911617b53d95f0bce05ff51779ff) |
| CI: offline tests, PostgreSQL integration, container smoke | **Successful** — [run 49085870657](https://github.com/VaishaliKumar2502/ai-customer-support/actions/runs/49085870657) | `098dfb2` |
| Targeted live verification of two prior failures and a related case | **3/3** correct routing, zero operational failures | `098dfb2` |
| Full development evaluation (latest measured) | **20/20** correct routing, gate passed | `098dfb2` |
| Full original regression (latest measured) | **23/24** correct routing, one technical failure, gate failed | `098dfb2` |
| Full original live regression (historical) | **24/24** correct routing, gate passed | [`bf76957`](https://github.com/VaishaliKumar2502/ai-customer-support/commit/bf76957ab79940ac7c71a4536d3a4a6179d114b2) |
| Full development evaluation (historical) | **18/20** correct routing, two technical failures, gate failed | [`20d2130`](https://github.com/VaishaliKumar2502/ai-customer-support/commit/20d2130e79cf48188808dab88bf344ec22ab0191) |
| Historical semantic evaluation | **14/24 → 20/24** passed all review dimensions; strict gate failed for both | `eval-baseline-v1` / `eval-candidate-v1` |

Evidence recorded 12–13 December 2026. The latest full runs on `098dfb2` reported **43/44 correct joint routing decisions (97.73%)**, 24/24 required handoffs, no observed unsafe reply decisions, and one technical failure (`slow-leak-first-contact`, `unverified_issue_evidence`). The development routing gate passed; the regression gate failed. These latest figures are supported by terminal output, not the corresponding raw JSON reports. Earlier uploaded JSON reports belong to different revisions. This is a curated synthetic benchmark, not a real-world accuracy estimate or semantic approval. The release patch adds a bounded first-contact valve diagnostic path tested offline; the full live scores above predate that change. Final locked tests and CI, revision-bound semantic review and an independent holdout remain outstanding. [Detailed evidence and limitations](docs/portfolio-release.md).

## What makes this an engineering project

A support system must do more than generate fluent text. It must preserve state, handle external failures, respect business policy and make its quality measurable. The design therefore separates probabilistic interpretation from deterministic decisions and keeps external side effects behind explicit boundaries.

| Engineering problem | Implemented approach |
|---|---|
| Non-deterministic LLM output | Typed classification and planning, reference-based grounding, structural checks, bounded correction, human handoff |
| Policy-sensitive support | Application-owned decision rules and source-version-bound responses for explicitly recognized scenarios; no autonomous refunds or shipments |
| Provider failures and quotas | Per-model PostgreSQL reservations, retries, fallback, cooldown, timeouts and technical deferral |
| Duplicate or interrupted processing | Durable claims, worker leases, unique identifiers, persistent event lifecycle |
| Uncertain external email delivery | Commit outbound intent before send, atomic receipt persistence, positive-evidence reconciliation; never blindly resend |
| AI quality regressions | Frozen datasets and knowledge snapshots, confusion matrices, latency metrics, six-dimension review and explicit quality gates |
| Security and release control | Recognizable prompt-injection/unsafe-output checks, attachment escalation, sandbox identity checks and blocked unattended startup |
| Operational visibility | Structured logs, reason codes, read-only local health and aggregate state endpoints, credential-free evidence dashboard |

## Architecture

```mermaid
flowchart TD
    G[Gmail thread and attachment flag] --> P[Persistent event claim and ticket]
    P --> C[Structured classification]
    C --> S{Mandatory handoff checks}
    S -->|Handoff| H[Human review acknowledgement]
    S -->|Eligible| K[Read-only policy snapshot]
    K --> V{Recognized explicit policy / issue?}
    V -->|Yes| B[Verified facts and Python rules]
    V -->|Other| A[LLM plan and evidence references]
    A --> R[Validate plan and permitted action]
    B --> F[Controlled reply or handoff]
    R --> F
    R -->|Open-ended reply| W[Structured answer-block composition]
    W --> F
    F --> D[Final decision and safeguards]
    H --> D
    D --> L[Durable outbound intent and receipt ledger]
    L --> G
    L --> DB[(PostgreSQL)]
    P --> DB
    K --> DB
    C -. model admission .-> Q[Shared quota and retry controls]
    A -. model admission .-> Q
    W -. model admission .-> Q
    Q --> DB
    E[Synthetic decision evaluation] --> C
    E -. sanitized recorded results .-> U[Static evidence dashboard]
```

This is a logical workflow, not an authorization to run the ordinary worker. The live evaluation runner starts at the decision boundary and never calls Gmail or the delivery pipeline. No database transaction is held open while waiting on an external model or Gmail request. The supported worker topology is sequential; persistent quota and claim controls address concurrency hazards, not proven distributed production throughput.

### Design decisions and trade-offs

- **PostgreSQL rather than an additional cache or queue:** the existing database provides durable transactional admission and work ownership. Remote database round trips add latency; a quota-store timeout fails closed and can be recovered through verified evaluation checkpoints.
- **Section-based retrieval rather than vector search:** the fictional business has a small structured policy corpus. A read-only snapshot, policy identifiers and content hashes provide traceability. No claim of embedding retrieval, fine-tuning or universal semantic entailment.
- **Conditional LLM use:** classification is model-based; recognized pressure, capacity and product-issue cases can use verified deterministic paths. Other cases use a planner and, if needed, a composer. This reduces avoidable model work at the cost of bounded recognizers and versioned policy maintenance.
- **Durability rather than an exactly-once promise:** Gmail and PostgreSQL do not share a transaction. Unknown send outcomes are reviewed or reconciled using positive evidence, not automatically replayed.
- **Evaluation before autonomy:** routing success is separate from factual correctness, completeness and release permission. Technical failures remain failures even when a safe handoff is returned.

[Architecture and data model](docs/architecture.md) · [Decision records](docs/architecture-decisions.md) · [Reliability](docs/ai-reliability.md) · [Delivery recovery](docs/email-delivery-reliability.md)

## Evaluation: from failures to engineering improvements

The original 24-case regression and additional 20-case development dataset cover product information, missing parts, pressure and capacity boundaries, multi-turn context, policy-sensitive requests, language, attachment flags and instruction overrides. Each run records the dataset, source revision/fingerprint, knowledge identity and execution settings. The strict semantic rubric evaluates correctness, groundedness, completeness, policy adherence, relevance and tone.

| Observed failure | Engineering response |
|---|---|
| Quoted facts or policy snippets rejected despite an otherwise useful answer | Application-owned evidence references; removed redundant quotation copying |
| Validated coverage excerpt not present verbatim in the generated response | Ordered answer blocks rendered by the application |
| Incorrect language despite deterministic rendering | Bounded language-consistency checks and diagnostic metadata |
| Planner omitted facts needed for a post-valve escalation | Recognized pressure-policy rules independently enforce the permitted step |
| Canonical panel identifiers and multi-turn issue intent failed validation | Verified numeric aliases and customer-role evidence; recognized product-issue paths |
| Database deferral interrupted a run | Verified-prefix checkpoint recovery; no rerunning completed cases |

The earlier three-case diagnostic confirmed correct routing for the three-panel case, missing-order follow-up and wall-anchor question. This supports targeted remediation, not generalization to every wording. Earlier defects and failed gates remain visible in the evidence dashboard. [Evaluation methodology](docs/ai-evaluation.md) · [Historical review](docs/evaluation-report.md) · [Latest product-issue remediation](docs/quality-verified-issues.md) · [Checkpoint design](docs/evaluation-resume.md).

## Try the dashboard without credentials

The dashboard is a static, dependency-free replay of sanitized recorded evidence, not a simulated live backend. Its release overview distinguishes full terminal-reported runs, targeted diagnostics, historical complete runs and reviewed semantic quality. The historical case explorer shows all 24 reviewed outcomes and selected sanitized excerpts.

```bash
python3 -m http.server 8000 --bind 127.0.0.1 --directory app/dashboard
```

Open [http://127.0.0.1:8000/](http://127.0.0.1:8000/). No Gemini, Gmail or database credentials are required. The public Pages URL becomes available only after the reviewed publication workflow succeeds.

![Earlier release evidence dashboard preview](docs/assets/release-overview.png)

*Design preview captured before the latest metrics refresh; the interactive dashboard contains the updated evidence.*

[Historical case explorer preview](docs/assets/case-explorer.png) · [Static publishing instructions](docs/deployment.md)

### FastAPI replay and Docker

```bash
uv sync --locked --dev
uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open [http://127.0.0.1:8000/dashboard/](http://127.0.0.1:8000/dashboard/). Swagger UI: `/docs`. Liveness: `/health/live`. In replay mode `/health/ready` and `/ops/summary` return 503 with `status: disabled`, intentionally.

Alternatively, after stopping any existing server on port 8000:

```bash
docker compose up -d --build --wait --wait-timeout 90
docker compose down
```

The default container is non-root, loopback-bound and credential-free; it does not run the worker. See [deployment](docs/deployment.md) for details.

## Reproduce offline tests

Use Python 3.13 and uv. The subshell below uses deliberately fake credentials and a non-reachable test database; it never requires your actual `.env` values.

```bash
uv sync --locked --dev
(
  export GOOGLE_CLIENT_ID=offline GOOGLE_CLIENT_SECRET=offline
  export GOOGLE_REFRESH_TOKEN=offline GOOGLE_API_KEY=offline GEMINI_API_KEY=offline
  export DATABASE_URL=postgresql://ci:ci@127.0.0.1:1/ai_customer_support_test
  export AI_QUOTA_BACKEND=memory AI_RATE_LIMIT_ENABLED=false RUN_DB_INTEGRATION=0
  uv run --locked ruff check app tests evals scripts/export_portfolio_evidence.py &&
  uv run --locked ruff format --check app tests evals scripts/export_portfolio_evidence.py &&
  uv run --locked python -m pytest -q
)
```

The CI pipeline additionally starts disposable PostgreSQL, applies all seven migrations and checks that integration tests are executed, not skipped. Container smoke verifies the replay API and dashboard without real credentials. Never run integration tests against a customer database or remote production Supabase project.

## Repository map

| Path | Responsibility |
|---|---|
| `app/ai/classifier.py`, `decide.py`, `agent.py` | Decision workflow, classification, planning and reply composition |
| `app/ai/customer_evidence.py`, `policy_records.py`, `verified_issues.py`, `pressure_policy.py` | Source references, bounded fact recognition and policy checks |
| `app/ai/rules.py`, `security.py`, `answer_plan.py` | Business constraints, input/output checks and response contracts |
| `app/ai/quota_*`, `resilience.py`, `workflow.py` | Shared quotas, retries, fallback and workflow deadlines |
| `app/db.py`, `pipeline.py`, `reconciliation.py` | Durable processing and external delivery lifecycle |
| `app/gmail.py`, `poller.py`, `sandbox_smoke.py` | Transport, sequential worker and explicitly selected sandbox demo |
| `app/main.py`, `ops.py`, `dashboard/` | FastAPI replay, local aggregate operations and static UI |
| `evals/`, `scripts/finish_quality_evaluation.py` | Dataset, metrics, review, checkpointed evaluation and batch launcher |
| `tests/`, `.github/workflows/` | Automated tests, CI and explicit static Pages publication |
| `supabase/migrations/`, `knowledge_base/` | Schema and fictional business policies |

## Controlled live use and limitations

Only use dedicated synthetic mailboxes, a synthetic database and authorized provider credentials. For local read-only database monitoring, explicitly start `PORTFOLIO_LIVE_OPS=1 uv run --locked uvicorn app.main:app --host 127.0.0.1 --port 8000`. The API is unauthenticated, so keep it loopback-only. Follow [operations](docs/portfolio-operations.md) and the [controlled demo](docs/demo-and-release.md) for setup and a selected-message smoke test. Do not run the ordinary poller or legacy playground/send scripts for public demonstration.

The project has not established representative customer traffic, independent holdout accuracy, full latest-revision semantic approval, authenticated hosted operations, commercial retention/backup procedures, staffed escalation SLA, or sustained load results. Source-reference membership is not semantic entailment or identity verification; English/German and product recognizers are deliberately bounded. Conservative token reservations can limit throughput. The public dashboard publishes recorded evidence only; it does not expose the database or authorize delivery. [Release scope and evidence](docs/portfolio-release.md).

## Development context and attribution

This portfolio extends the [Datalumina customer-support automation tutorial](https://learn.datalumina.com/docs/customer-support-automation/) with reliability engineering, explicit business-policy safeguards, evaluation/review infrastructure, delivery reconciliation, extensive automated verification and an evidence dashboard. It was developed with AI-assisted coding and iterative testing; the repository documents observed failures and decisions rather than claiming the tutorial or model technology as original work.

Maintainer: **Vaishali Kumar** · [GitHub profile](https://github.com/VaishaliKumar2502)
