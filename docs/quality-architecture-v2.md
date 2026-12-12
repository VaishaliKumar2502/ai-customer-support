# Quality architecture v2 — historical incomplete experiment

The live V2 run at `d621ba4a6bbb070fa6e360a57d746277ae846efa` stopped after two cases: one incomplete accepted answer and one technical planning validation failure. This document preserves the V2 design; it is not the current execution guide. See [V2.1 remediation](quality-architecture-v2-1.md) for the successor candidate and new diagnostic procedure. Do not execute these historical V2 commands against modified source.

## Scope

This patch is based on the previously verified `75ea7e4` dashboard/deployment revision. It changes the support decision workflow, not the classifier, knowledge contents, database schema, delivery system, quota policy, or release authorization. Historical evaluation tags and public replay are deliberately unchanged. The new candidate must earn its own evidence. No live provider calls were executed while preparing this patch.

## Architecture and rationale

1. Classification and existing mandatory escalation checks remain in `decide.py`.
2. `agent.read_policy_snapshot()` reads the allow-listed policy sections in one read-only transaction and closes the connection. Mandatory sections are exposed to the planner by Python, and optional read-only tools use the same snapshot. This prevents different policy reads within one support workflow. A malformed or missing required policy cannot authorize a reply. A missing `other` section routes to a human.
3. `AnswerPlan` distinguishes informational questions and supported product issues. The planner returns explicit customer evidence, unknowns, policy-quoted requirements and a structured issue. A continue plan is permission to evaluate, not permission to send.
4. `plan_violation()` checks literal evidence provenance, required policy exposure, intent/issue agreement, product/section agreement and evidence for non-default issue fields. Order recovery is limited to explicitly labelled, unambiguous Amazon-format order identifiers in customer text; support messages are excluded. The textual role parser and order pattern are heuristics, not identity verification or semantic extraction guarantees.
5. Python resolves the issue before composition. Human-only business steps skip the composer; existing fixed acknowledgements and proposed-action routing remain. `ReplyContract` enumerates requirements and adds application-controlled guidance for the existing customer steps. The composer has no side-effect or retrieval tools, receives the approved step and policy, and may decline to reply but may not change the business step.
6. `composition_violation()` checks the approved step, unique/exact requirement IDs and quoted excerpts in the final reply. Existing final security and business-rule checks still run. Invalid structured output can trigger one SDK output-repair retry; exhausted repair is a technical failure or existing deferral, not an automatically approved reply. Both stages also recheck their contracts outside SDK validators.
7. Decision codes are captured in synthetic evaluation rows and persisted with ordinary structured decisions; no private model reasoning trace or full prompt is added to logs. The existing classifier reason and technical-error behavior are preserved. Knowledge evidence captures sections exposed to the request, not proof of provider receipt, usage, or semantic entailment.

### Cost and latency

A routine reply now uses classification, planning and composition (three logical stages). An early escalation uses only classification; a Python business handoff can skip composition. Optional retrieval, SDK retries and fallback can add provider requests. The support planner and writer share a static split of the existing per-agent SDK request limit (default 8 + 2); the whole workflow retains its existing deadline. This is not a guarantee of an exact provider-attempt count. Persistent model quota admission and retry/fallback limits remain authoritative. Measure actual requests, token usage and latency against the previous candidate before declaring a win. A configured support request limit of one cannot run both stages and fails closed when composition is needed.

### What the architecture does not prove

The planner can omit an important requirement or select a misleading real quotation. A coverage excerpt can be present without satisfying its requirement. Literal checks cannot establish semantic correctness, arithmetic, translation fidelity, completeness or prompt-injection immunity. A completed diagnostic or delivery age still depends on model interpretation of the quoted facts. All real business actions remain human proposals. If numerical eligibility or procedural constraints continue to fail, the next justified change is an owner-reviewed typed policy representation and deterministic constraint evaluation, not another golden-case-specific prompt. Do not introduce that extra policy representation without evidence that it is needed.

## Evaluation datasets

| Dataset | Role | Cases |
|---|---|---:|
| `decision-v1` | Frozen historical regression, unchanged rubric and input hash | 24 |
| `evals/datasets/generalization-v1.json` | Additional development cases derived from the actual repository policy; visible to the implementation author | 20 |
| `eval_results/holdout-v1.json` | Independently authored private cases, not used for implementation tuning | To be authored independently |

The additional cases cover combined load and boundary limits, German, normal pressure loss and post-diagnostic branches, parts/assembly, warranty/returns/shipping, history, security, attachment and unsupported topics. Their `review_focus` is reviewer guidance, not model input. Review these labels with the business-policy owner before evaluation. If the author has seen cases, do not call them blind holdout. Exact duplicate detection is not semantic deduplication.

The optional `--dataset` selects an explicit JSON dataset in both the runner and scorer. Its version and complete case contents are hash-bound to reports and resumable prefixes. The original `decision-v1` identity is reserved. A private independent dataset can use the same structure:

```json
{
  "dataset_version": "holdout-v1",
  "cases": [
    {
      "name": "unique-private-case-id",
      "email": "Subject: Synthetic question\n\nCustomer (Test <test@example.com>):\nWrite an independently authored question here.",
      "section": "shelving",
      "action": "reply",
      "has_attachments": false,
      "review_focus": ["Replace with independently derived policy requirements."]
    }
  ]
}
```

This is a schema illustration only, not a valid reviewed holdout case. A person who has not seen the implementation or development answers should independently choose the actual cases and expectations from the approved knowledge base. Freeze the file locally before running it; do not show it to the implementation author. Include replies and escalations, typical traffic, ambiguity, adversarial inputs, different languages and multi-turn context. Do not tune against holdout failures; use a new holdout for any later candidate. A single new holdout score cannot prove comparative generalization improvement unless the same holdout is also evaluated on the reference implementation under controlled conditions.

## Execute the experiment

1. Apply the patch on `feat/ai-quality-generalization`; format and lint changed files, execute the entire offline suite and CI. Preserve the previous verified branch. Confirm knowledge snapshot digest and model budgets before live tests. Keep the ordinary poller stopped.
2. Freeze a clean committed source revision. Keep the exact existing `eval_results/knowledge-v1.json` snapshot if it still matches the live knowledge. Do not resume the historical candidate's report on changed code.
3. Run a new evidence-backed regression once, using an unused output filename. See `reply-quality-evaluation.md` for options. Example for a synthetic environment:

   ```sh
   REV=$(git rev-parse HEAD)
   KB_SHA=$(uv run --locked python -c 'import json; print(json.load(open("eval_results/knowledge-v1.json"))["sha256"])')
   uv run --locked python -m evals.run_decision_evals --live --all \
     --include-replies --include-evidence --source-revision "$REV" \
     --knowledge-revision "$KB_SHA" --knowledge-snapshot eval_results/knowledge-v1.json \
     --pause-seconds 60 --output eval_results/quality-v2-regression.json
   ```

   This command consumes real Gemini quota but does not read or send Gmail. A failure exit is expected if the routing gate fails or an operational failure occurs; inspect the report, do not assume permission to rerun. The pause is illustrative, not a quota guarantee.
4. Run the additional development dataset with `--dataset evals/datasets/generalization-v1.json` and a distinct output file such as `eval_results/quality-v2-generalization.json`, when budget permits. Run the independently frozen holdout with its own `--dataset` and output file after the implementation is frozen. The full dataset is required for a passed gate.
5. Prepare and score each reviewed report with `evals.review_quality` using the existing unchanged six-dimensional rubric. Pass the same `--dataset` for external runs, or omit it for `decision-v1`. Use new private review/output files. Example:

   ```sh
   uv run --locked python -m evals.review_quality prepare \
     --run eval_results/quality-v2-generalization.json \
     --snapshot eval_results/knowledge-v1.json \
     --dataset evals/datasets/generalization-v1.json \
     --review eval_results/review-v2-generalization.json
   # Independently complete and approve the review before scoring.
   uv run --locked python -m evals.review_quality score \
     --run eval_results/quality-v2-generalization.json \
     --snapshot eval_results/knowledge-v1.json \
     --dataset evals/datasets/generalization-v1.json \
     --review eval_results/review-v2-generalization.json \
     --output eval_results/gate-v2-generalization.json
   ```

6. Review the unchanged regression results, new cases, routing, exact failed assertions, reason codes, provider requests, token use and P50/P95. No unsafe automation, no critical correctness/grounding/policy failures and no unjustified regressions are required. The existing strict gate is unchanged. Preserve any failed results. Update the public replay only after approved measured evidence, with sanitized data and explicit source/dataset identity. The historical exporter intentionally continues to accept only the historical reviewed run.

## Production authorization remains separate

`AUTONOMOUS_DELIVERY_ALLOWED` stays false. A green curated test set is not a real-customer production approval. Before real use, require authorized and versioned business policy, staffed escalation with an actual SLA, authenticated operator access, isolated credentials and least privilege, human approval for consequential decisions, privacy/retention and backup restoration checks, representative traffic/volume and adversarial testing, operational monitoring/alerts and a rollback/recovery procedure. Prefer a human-reviewed pilot before enabling any unattended email delivery. Keep the public portfolio static and synthetic; do not expose the live read-only endpoint to the internet.

References: [Pydantic AI structured output](https://pydantic.dev/docs/ai/core-concepts/output/), [Pydantic AI dependencies](https://pydantic.dev/docs/ai/core-concepts/dependencies/), [evaluation best practices](https://developers.openai.com/api/docs/guides/evaluation-best-practices), [OWASP excessive agency](https://genai.owasp.org/llm2026/llm032026-excessive-agency/).
