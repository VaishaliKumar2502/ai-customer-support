# System architecture and failure boundaries

## Scope and component boundaries

The workload is low-volume support for a fictional retailer. The supported topology is one sequential email worker, not distributed workers. For this release, only the local read-only API and explicit sandbox smoke runner are permitted; the general poller is not started. The normal `run_worker()` entry point calls `require_autonomous_delivery()` and is blocked by the checked-in release decision. This is a startup safety guard, not a universal authorization boundary for arbitrary Python calls or legacy scripts.

| Component | Input → output | Ownership |
|---|---|---|
| `gmail.py` | Gmail message/thread → formatted text, MIME and labels | Transport; paginated discovery; recursive filename-based attachment detection |
| `pipeline.py` | Message ID → persistent processing outcome | Claim, ticket/inbound persistence, skip checks, decision, delivery authorization, receipt and label repair |
| `classifier.py` / `schemas.py` | Thread text → validated structured classification | Category, language and needs-human signal; schema validation does not establish factual truth |
| `decide.py` / `rules.py` / `security.py` | Classification + agent output → `Decision` | Deterministic mandatory escalation, business actions and recognizable unsafe-output signatures |
| `agent.py` / `answer_plan.py` | Thread + policy snapshot → plan, approved step, conditional composition | Deterministic mandatory retrieval, evidence references and structural answer-block coverage checks, read-only optional tools; no shipment or refund execution tools |
| `policy_records.py` / `policy_answers.py` | Exposed snapshot + selected policy references → source identities and controlled responses | Request-local references, exact section revision checks, English/German capacity guidance and valve procedure; unreviewed revisions and unsupported controlled routes hand off |
| `quota_store.py` / `quota_controller.py` / `rate_limiter.py` / `resilience.py` | Model attempt → admission, response or bounded failure | Namespace policy, per-model budgets and cooldown, retry/fallback, deferral |
| `db.py` / `reconciliation.py` | Durable work and external receipt evidence → state transitions | Ownership and transaction boundaries; never resend from reconciliation |
| `main.py` / `ops.py` / `dashboard/` | HTTP GET → historical evidence, status or aggregate counts | Separate read-only API; live DB access explicitly enabled; no email or model activity |
| `evals/` | Synthetic cases + reviewed knowledge → routing metrics, evidence, review and gates | Opt-in live decision workflow; offline scoring; no email delivery |

## Successful delivery sequence

```mermaid
sequenceDiagram
    participant G as Gmail API
    participant P as Email pipeline
    participant DB as PostgreSQL
    participant W as Decision workflow
    participant Q as Quota admission
    participant M as Gemini
    P->>DB: start_event(message ID): claim + lease
    P->>G: Read message and thread
    P->>DB: Save ticket and inbound message
    P->>W: Thread through selected message + attachment flag
    W->>Q: Reserve each model attempt
    Q->>DB: Short reservation transaction
    DB-->>Q: Committed admission
    Q-->>W: Admit or defer
    W->>M: Classification
    M-->>W: Structured classification
    opt Eligible for support planning
        W->>DB: Read one policy snapshot
        DB-->>W: Close read transaction
        W->>Q: Admit planning attempt
        W->>M: Plan with policy and customer evidence references
        M-->>W: Structured answer plan
        W->>W: Validate references and bounded extracted values; resolve permitted step
        opt Customer-facing reply permitted
            alt Covered controlled policy
                W->>W: Check source revisions and render controlled conditional guidance
            else Open-ended reply
                W->>Q: Admit composition attempt
                W->>M: Compose with approved step and requirements
                M-->>W: Ordered answer blocks with requirement IDs
            end
            W->>W: Final applicable contract and security checks
        end
    end
    W-->>P: Reply or fixed human handoff
    P->>DB: prepare_delivery: persist intent under claim
    DB-->>P: Commit before external send
    P->>G: Send prepared MIME
    G-->>P: Receipt with Gmail message/thread identity
    P->>DB: confirm_delivery: atomic event/message/ticket update
    P->>G: Apply labels
    P->>DB: Record labels applied
```

The diagram describes the V2.3 planning path, not a measured new semantic result. The later [pressure policy](quality-final-pressure-fix.md) and [verified issue handling](quality-verified-issues.md) paths can resolve explicitly recognized claims before the planner; see the current [portfolio evidence](portfolio-release.md). See [V2.3 implementation and verification](quality-architecture-v2-3.md). The diagram simplifies retries and validation. The classifier runs before mandatory attachment/instruction-override checks. A technical deferral can prevent a send. The system does not perform a live refund or ship a replacement; proposed actions go to a human. No database lock is held during Gmail or Gemini requests.

## Event lifecycle

```mermaid
stateDiagram-v2
    [*] --> processing: Atomic claim
    processing --> skipped: Guard rejects email
    processing --> deferred: Technical deferral before send
    deferred --> processing: Due and eligible
    processing --> failed: Retryable failure or expired lease before send
    failed --> processing: Retry budget remains
    processing --> review: Retry budget exhausted or uncertain delivery (including expired lease)
    processing --> processed: Receipt committed atomically
    review --> processed: Positive send evidence and confirmation
    note right of review
        No automatic resend of uncertain delivery.
        Manual closure remains in review with closure timestamp.
    end note
    note right of processed
        Label repair is independent of receipt confirmation.
    end note
```

If Gmail accepts a message but its receipt is lost, the database already contains an outbound identity and decision. Reconciliation looks for a single matching sent message (thread, outbound Message-ID, sender and body). Missing evidence does not prove that no send occurred. The review remains unresolved if evidence is absent/ambiguous. Gmail acceptance is not proof of recipient delivery or reading. The body extraction fallback uses a snippet when a plain-text part is missing, so reconciliation is not a perfect external identity guarantee. Transport-level replay and external system behavior cannot be ruled out. No exactly-once external delivery claim.

## Data and memory model

```mermaid
erDiagram
    TICKETS ||--o{ MESSAGES : contains
    TICKETS o|--o{ EVENTS : delivery_ticket
    AI_QUOTA_STATE ||--o{ AI_QUOTA_ATTEMPTS : reserves
    TICKETS {
        bigint id PK
        text gmail_thread_id UK
        text status
    }
    MESSAGES {
        bigint id PK
        bigint ticket_id FK
        text gmail_message_id UK
        text direction
        text body
    }
    EVENTS {
        bigint id PK
        text gmail_message_id UK
        text status
        uuid claim_token
        timestamptz lease_expires_at
        timestamptz next_attempt_at
        text outbound_message_id UK
        text outbound_gmail_id UK
        jsonb delivery_decision
    }
    KNOWLEDGE_BASE {
        bigint id PK
        text section
        text title
        text content
    }
    AI_QUOTA_POLICY {
        text namespace PK
    }
    AI_QUOTA_STATE {
        text namespace PK
        text model_id PK
    }
    AI_QUOTA_ATTEMPTS {
        bigint id PK
        text namespace FK
        text model_id FK
        timestamptz admitted_at
        int input_tokens
    }
```

Quota attempts reference quota state through a composite foreign key on namespace and model ID. The quota policy is coordinated logically by namespace. See the seven SQL migrations for the complete schema, constraints, indexes and quota functions. Application state and inbound/outbound messages persist in PostgreSQL; conversation context for AI decisions comes from the Gmail thread through the selected message, not from replaying the `messages` table. Knowledge is section-based retrieval from PostgreSQL, not embedding search. The LLM does not acquire durable memory merely by generating a reply. Evidence capture is task-local (`ContextVar`) and enabled only for evaluation. Large threads can increase context and quota demand; no universal context-window management guarantee is established.

## Operational view

The credential-free dashboard displays the static revision-specific release evidence overview and loads only the sanitized historical evidence projection for case details. In default replay mode, readiness and summary return HTTP 503 with status `disabled`. In explicitly enabled local operations mode, read-only FastAPI probes use the existing synchronous DB client with session timeouts. Readiness checks selected tables, delivery columns and nonempty required knowledge sections plus configuration. It does not certify the whole schema, credentials, provider reachability, actual quota policy, RLS behavior or answer quality. Aggregate counts are point-in-time observations, not service-level objectives or time-series monitoring. See [operations](portfolio-operations.md).
