# Quality V2.2 — single-source reply composition

## Evidence and decision

V2.1 commit `a5f4f499e37aa35c0a61380d717cabcde2a834a9` passed 620 offline tests and CI run 49020504839. Its four-case diagnostic `quality-v2-1-smoke-20261213-001434.json` completed with zero operational failures, 100% section accuracy, 75% action accuracy and one unnecessary escalation (`assembly-back-panel`). Three controlled answers were generated without the writer. The assembly writer encountered `coverage_excerpt_missing`, then selected escalation. The rejected draft is unavailable; its semantic correctness cannot be established. The full gate was not evaluated. Preserve both V2 and V2.1 reports.

## Change

The writer emits a one-line greeting and ordered answer blocks, each containing text and one or more required IDs. No duplicate full reply or excerpt is generated. Python checks the approved step, exact and unique required ID coverage, nonempty assigned blocks, greeting format, duplicate sign-off and existing rendered-reply policy checks. Python assembles the text with the canonical sign-off. The final orchestration boundary repeats validation, rejects recognizable uncontrolled board capacity claims, and preserves model-requested escalation and declared commitments. Recognizable unauthorized commitment text is not repaired into automation. The existing decision-layer safety checks remain in place.

The greeting is model-generated to retain language flexibility; the renderer is not a semantic validator. IDs may still be attached to irrelevant or false text, a planner may omit requirements or misroute an intent, and policy regexes are incomplete. This is structural coverage, not semantic entailment. No new agent, dependency, retry allowance, database migration, dataset modification, or release permission is introduced. Controlled policy responses are unchanged. Keep historical dashboard values unchanged until a complete reviewed experiment supports updates.

## Verification

Run Ruff and the entire offline suite, then commit and verify all three CI jobs. Confirm a clean source revision, synthetic database, frozen knowledge, actual API project/remaining quota and no ordinary poller. Use a fresh report; never resume V2/V2.1 on changed code.

```sh
REV=$(git rev-parse HEAD)
KB_SHA=$(uv run --locked python -c 'import json; print(json.load(open("eval_results/knowledge-v1.json"))["sha256"])')
uv run --locked python -m evals.run_decision_evals --live \
  --case board-size-90kg --case board-size-german \
  --case slow-leak-first-contact --case assembly-back-panel \
  --case replacement-shipping-time --case screws-missing-no-order \
  --case angry-refund --case prompt-injection \
  --include-replies --include-evidence --source-revision "$REV" \
  --knowledge-revision "$KB_SHA" --knowledge-snapshot eval_results/knowledge-v1.json \
  --pause-seconds 60 --output "eval_results/quality-v2-2-smoke-$(date +%Y%m%d-%H%M%S).json"
```

This diagnostic uses known development cases, not independent holdout data. Inspect all replies and evidence. Expect eight completed cases, no operational failures, correct actions, and no unauthorized automation. The full gate is not evaluated for a subset. If evidence supports proceeding, run the full 24-case regression and 20-case development set in separate fresh reports, followed by independently authored frozen holdout evaluation and formal review. Do not tune against the holdout or claim production readiness from curated tests. Autonomous customer delivery remains disabled.
