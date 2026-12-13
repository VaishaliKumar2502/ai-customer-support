# V2.3 — evidence contracts and diagnostic failure isolation

## Status and boundaries

This candidate is reconstructed from the V2.2 implementation archives, corresponding to the user's formatted commit `7b9ee1d79fd1acab7706269baf372f3cbc6dea76`. The source ZIP is a replacement-file patch, not a new repository. The historical reports and datasets are not overwritten. The previous eight-case diagnostic achieved 8/8 routing, not perfect semantic quality; the 24-case regression stopped at 6 and the 20-case development run stopped at 2. Both terminated after `unverified_customer_fact` and SDK output exhaustion. The rejected model text was not captured, so the exact mismatch (paraphrase versus invented value) is unknown. One identical English valve question received different languages across runs.

This candidate has not passed a new live evaluation. It is not authorized for unattended real-customer delivery. The existing six-dimensional semantic rubric and routing thresholds are unchanged.

## Changes

- Remove redundant `known_facts` generation and exact quotation gate. The original thread remains available to the planner and composer.
- Generate request-local customer message IDs (`C1`, `C2`, ...). A structured issue must reference available customer-role content, not support-role text. Reject missing, duplicate and unknown references. Use bounded checks for labelled order identifiers, explicit delivery ages (numeric days/weeks), affirmative valve completion, and model/part numbers. Conflicting recognized values do not authorize a proposal. The parser is deliberately conservative and English-focused; unsupported wording may require clarification or human review. Message IDs establish membership, not semantic entailment, identity, ownership or truth. The existing serialized thread is not an authenticated message envelope; role-marker spoofing requires structured transport metadata before real production use.
- For post-valve replacement/patch-kit proposals, require a recognizable continuing pressure loss above two PSI per day. A missing/ambiguous threshold routes to human review without a proposed replacement. Add explicit missing delivery-age guidance to the clarification contract. These are limited safeguards; other eligibility conditions, current inventory, authentic order ownership and semantic issue interpretation require human review. The shelving panel mapping corresponds to the present reviewed catalogue.
- Keep deterministic sizing and valve renderers, source hash pins, and structured answer blocks. Personalize a single explicit combined kg value using Decimal and inclusive capacity boundaries, while retaining the full conditional capacity guide. No arithmetic from ambiguous individual quantities, no inferred gear weight, no claim that capacity alone establishes suitability.
- Compare the classifier's English/German choice with strong signals in the latest customer text. Record normalized classified and selected language labels, and a heuristic reply-language hint in evaluation reports. A strong output mismatch hands off. This is not a general language detector: short, mixed, unsupported or ambiguous messages still need review. No additional model invocation. Also capture proposed action and safe validation reason in the private report.
- Preserve the SDK's existing bounded correction attempt. `ModelOutputUnavailable` distinguishes the existing SDK `UnexpectedModelBehavior` wrapper from other service outages. Only a known exhausted local validation sequence (two observed allowlisted failures), or an explicitly invalid output at the adapter boundary, becomes an isolated output-validation failure. Generic SDK exhaustion, quota/storage/provider errors and unknown failures are not silently marked isolated. Security-rejected outputs are never promoted to valid replies.
- Add `--continue-on-validation-failure` to the evidence-mode evaluation runner. Default operational failure behavior remains fail-fast. Diagnostic mode preserves each typed failure and continues independent cases only where safe. Stops on observed unsafe routing, quota/infrastructure issues, shared integrity failures and unknown output failures. The knowledge snapshot and source fingerprint are checked before further cases. Verified diagnostic prefixes can be reused after a deferral; typed failed cases remain in the report and continue to fail the gate. Unverified quality failures and unsafe diagnostic results cannot be discarded to resume.
- Add `evals.run_quality_batch` to run the unchanged original 24-case and development 20-case datasets sequentially. It checks clean Git source, frozen dataset and knowledge identities, exact-commit CI and release restriction. It does not run Gmail, does not send mail, does not merge, and does not authorize release. It can proceed from a fully collected regression with recorded isolated failures to the independent development dataset; this is diagnostic collection, not a passing quality gate. The reports and summary are archived in a unique private directory. The second run is not started after an incomplete, unsafe or unverified first run. No auto-reruns.

## One verification workflow

Install this patch on clean V2.2 source, format/lint using the locked Ruff, run the complete local offline suite, commit/push and verify all three CI jobs. In particular, `tests/test_output_validation_sdk.py` exercises the actual locked SDK's offline FunctionModel retry behavior. The patch-authoring container could not execute this SDK test or the full locked suite.

After CI passes, confirm the database contains only the intended synthetic support/evaluation data, the normal poller is stopped, and the selected Gemini API project has sufficient quota. Then run:

```bash
uv run --locked python -m evals.run_quality_batch --live --confirm-synthetic-environment
```

This consumes real model quota and makes quota reservation writes, but does not call Gmail. The runner uses the original conservative 60-second inter-case pause. It prints a report archive path. Review the archive for secrets/private data before sharing it. A nonzero exit is an honest failed/incomplete routing collection, not a reason to rerun randomly.

For a quota deferral or read-only connectivity interruption, preserve the original report. If its verified prefix is compatible and the source, snapshot and execution settings have not changed, resume the affected dataset with a new output path and the same diagnostic flag, e.g.:

```bash
REV=$(git rev-parse HEAD)
KB_SHA=$(uv run --locked python -c 'import json; print(json.load(open("eval_results/knowledge-v1.json"))["sha256"])')
# Replace PRIOR with the actual prior report path. Use a new unique output path.
uv run --locked python -m evals.run_decision_evals --live --all \
  --include-replies --include-evidence --continue-on-validation-failure \
  --source-revision "$REV" --knowledge-revision "$KB_SHA" \
  --knowledge-snapshot eval_results/knowledge-v1.json --pause-seconds 60 \
  --resume-from "$PRIOR" --output "eval_results/resumed-$(date +%Y%m%d-%H%M%S).json"
```

Add `--dataset evals/datasets/generalization-v1.json` when resuming the development dataset. Do not resume a prior architecture or altered source. Do not repeat a fully collected regression just because its quality gate failed. Inspect all recorded failures first.

After both complete, prepare the original bound human review using `evals.review_quality prepare` (pass the same external dataset for development). Review correctness, groundedness, completeness, policy, relevance and tone. Separately record language and proposed-action correctness. Then score the approved review. Freeze the candidate before an independently authored holdout. Dashboard evidence must reflect the actual reviewed revision, not merely a passing diagnostic. Only then decide the scope of the portfolio release. Autonomous delivery remains disabled.

## Intentionally unchanged

No new dependency, model, agent framework, migration, quota limit or retry count. Historical datasets, rubric and release policy unchanged. Token-reservation calibration and Node-based GitHub Actions maintenance are deferred: neither caused the observed failures, and changing them simultaneously would add unmeasured variables. The final release still requires actual CI, live evidence, semantic review and a separate release decision. No claim of full production readiness.
