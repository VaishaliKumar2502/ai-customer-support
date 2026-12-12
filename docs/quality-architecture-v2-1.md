# Quality architecture V2.1 — controlled policy remediation

## Evidence and scope

V2 (`d621ba4a6bbb070fa6e360a57d746277ae846efa`) passed 581 offline tests and all three CI jobs (49014308618). Its live regression `quality-v2-regression-20261212-232349.json` attempted two of 24 cases, then stopped. The local file SHA-256 recorded by the operator was `d1e5362ffd5f52d165d62ee71df848efa6b6fb2aa41c47fe0af1144563aa398d`. Preserve that private report. Case one omitted combined rider/gear weight; case two failed `unverified_policy_requirement` twice and became a technical handoff. The rejected quotation was not captured, so translation is a possible explanation, not a confirmed root cause. The overall V2 gate was not evaluated. Never compare its two-case metrics to a complete 24-case run.

The measured limitations justify two narrow changes. Do not change the classifier, knowledge files, business rules, quota estimator, resilience, database migrations, frozen evaluation datasets, existing rubric, historical dashboard, release policy or email transport to obtain a passing score.

## Policy reference design

`policy_records.py` groups complete `##` policy blocks from the already exposed request snapshot, retaining conditions and procedural continuations. Each record has a short reference (for example, `paddle-boards:1`) and a SHA-256 content identity computed by the application. Reference numbering is per section; exposing another section cannot renumber existing records. Short references are valid only inside the same immutable request snapshot, not across revisions. The model sees the short reference, section, heading and content. The application resolves the returned reference to the exact exposed block; the model does not generate the source quotation. Optional tools expose a catalog of the same records. Whole-section evaluation evidence capture remains unchanged, preserving compatibility with existing frozen knowledge snapshots and offline scoring.

A valid reference proves only membership in the exposed policy catalog, not semantic relevance or correct inference. Unknown references and global-only support remain rejected. Customer and issue evidence still use literal customer-text excerpts; these checks are not semantic or identity verification. Model retries are not increased. Logs include validation reason, invalid requirement positions and catalog size, not raw customer text, prompt or arbitrary model-produced IDs. Existing generic technical failure handling remains if SDK repair is exhausted.

## Controlled responses

`policy_answers.py` implements two deliberately bounded branches:

- A supported information plan that selects the sizing policy and no unrelated domain record receives a deterministic English/German conditional capacity guide. It includes all three official limits, combined rider-and-gear weight, suitability notes and no listed capacity above 130 kg. It does not extract customer weights, presume missing equipment weighs zero, or assert that a particular customer meets a limit. A conditional guide may be less personalized than a correctly grounded calculated recommendation. This is a deliberate trade-off until reliable quantity extraction is independently verified.
- A Python-approved `valve-check` step receives all four published diagnostic steps and the conditional follow-up for pressure loss greater than 2 PSI over 24 hours, including the missing information to provide. This does not rely on the planner selecting the valve procedure itself. Customer details already supplied need not be repeated. Human-only business steps still return before rendering.

The capacity values and fixed bilingual responses are candidate policy representations derived from the frozen synthetic knowledge, not hardcoded answers to particular test questions. The code checks SHA-256 of the exact board, brand and escalation sections before any board-related customer reply reaches the controlled/ordinary rendering decision. Changes to these sections require reviewing the fixed wording and business implications before updating those version bindings. This deliberately conservative behavior can temporarily reduce automation when policy changes; a future real deployment should have an authorized policy publication and review process. Do not refresh hashes automatically to bypass an unapproved policy change.

Unsupported controlled languages, stale policy and mixed *selected* domain policies hand off. This does not prove the planner detected all intents. A conservative numerical-weight text guard also rejects free-form board replies containing recognizable weight claims outside the controlled route; this is not a semantic classifier, can miss paraphrases and can reject benign claims. The planner can still choose the wrong policy, extract wrong facts, omit an intent or misidentify the language. English and German wording requires human language/policy review. No claim is made that these controls eliminate hallucination or provide comprehensive production safety.

For unrelated supported policies, the existing validated composer remains. `decide.py` passes the classified language and preserves final business/security checks; successful controlled replies carry `approved_policy_answer` in the decision/evaluation reason code. No new model stages are introduced. A covered reply skips the writer call, while optional retrieval, SDK validation repairs and model fallback can still add provider requests. Model budgets, token reservation and provider quota remain unchanged. No new Python dependencies or migrations.

## Verification and experiment sequence

1. Install on the clean quality-generalization branch based on V2. Run Ruff and the complete offline suite; require zero failures. Commit and verify all three CI jobs before live inference. The prior 581 tests and prior CI are not evidence of this patch passing. Keep the original frozen snapshot, original datasets, and human review rubric unchanged.
2. Verify the old incomplete V2 report still exists; do not resume it on changed code. Confirm actual API project/quotas and billing, synthetic database, no ordinary worker, clean source and matching live knowledge. Use a new output file for every run.
3. Run a small diagnostic subset first. The original runner supports repeated `--case` options. Example from a clean committed revision:

   ```sh
   REV=$(git rev-parse HEAD)
   KB_SHA=$(uv run --locked python -c 'import json; print(json.load(open("eval_results/knowledge-v1.json"))["sha256"])')
   uv run --locked python -m evals.run_decision_evals --live \
     --case board-size-90kg --case board-size-german \
     --case slow-leak-first-contact --case assembly-back-panel \
     --include-replies --include-evidence --source-revision "$REV" \
     --knowledge-revision "$KB_SHA" --knowledge-snapshot eval_results/knowledge-v1.json \
     --pause-seconds 60 --output "eval_results/quality-v2-1-smoke-$(date +%Y%m%d-%H%M%S).json"
   ```

   This makes real model requests but sends no Gmail messages. Inspect every reply, reason code and evidence against policy. For a subset, `Gate: not_evaluated` is expected even when all selected cases execute successfully; a nonzero exit or operational failure is a blocker. Do not claim a passed full gate. Do not resume a subset into a full run merely to reuse outputs selected out of the original order. This smoke is known development data, not independent generalization evidence.
4. If the smoke supports proceeding, evaluate the complete original 24 and the 20 additional development cases, each as a new report; evaluate separately authored unseen holdout cases on frozen candidates. Use the same dataset identities and unchanged review rubric. For comparative generalization, use the same independent holdout on the reference and candidate; preserve all runs. Do not repeatedly tune against the holdout. Measure quality, unsafe automation, unnecessary escalation, latency, actual provider requests/tokens and operational failures. Stop and diagnose any real failure before spending further quota.
5. Only update the dashboard or release gate based on complete, approved measured results. The historical dashboard is not a report on V2 or V2.1. Unattended delivery remains blocked. A passed curated quality gate alone would not authorize production use.
