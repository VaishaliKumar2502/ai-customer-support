# Decision evaluation (Step 5A)

The original 18 golden examples remain unchanged. Six synthetic workflow cases
extend attachment and escalation coverage. Expectations come from existing
classifier instructions and business rules; the knowledge-base source itself was
not present in the archived files. Review all expectations against the actual
business policy before treating them as independently adjudicated ground truth.

## Run

- Offline listing: `uv run python -m evals.run_evals --list`
- Smoke sample: `uv run python -m evals.run_evals --live --limit 3 --output eval_results/decision-smoke.json`
- Full run: `uv run python -m evals.run_evals --live --all --pause-seconds 10 --include-replies --output eval_results/decision-baseline.json`

Use a synthetic-data database/environment, keep the normal poller stopped, and
verify remaining provider quotas and billing tier before running. Live runs use
actual AI workflow and quota storage, not Gmail. One case can consume multiple
provider attempts. The runner requires persistent quota configuration and stops
on technical escalation, quota deferral or unexpected exception. It does not
perform an extra retry beyond the application's existing policy. Output files
must be new; reports are checkpointed after each case. Replies are omitted unless
explicitly requested. Keep generated artifacts private and out of Git.

## Metrics and limitations

These are **final workflow** category and action metrics, not direct measurements
of the classifier in isolation. Failed cases count in the accuracy denominator
and as failed predictions in confusion matrices. A technical escalation is not
credited as a successful business escalation. The current decision contract
identifies technical escalation with the existing `Technical AI failure:` reason
prefix; a typed failure status would be more robust if that contract changes.

The initial full-suite acceptance gate requires 90% section, action and joint
accuracy, zero expected-escalation cases returned as automated replies, and
zero operational/invalid-output failures. These are provisional engineering
criteria, not industry standards or proof of safety. Partial runs cannot pass a
full gate. Successful latency uses nearest-rank percentiles; sample count is
reported and small-sample P95 is not a stable production estimate.

The gate measures routing, not factual correctness, policy compliance of reply
text, completeness, real delivery, or prompt-injection resistance. A reply can
pass routing and still be unsafe. A failed baseline is evidence for subsequent
improvement, not a reason to change expected answers to match the model.

CI executes offline metric tests only, with existing external-service guards.
The live evaluation remains manual to avoid consuming provider quota in CI.
The legacy `evals.run_evals` module now delegates to the explicitly opted-in
runner. The Pydantic Evals dependency is not removed in this batch.

Record the source commit, knowledge-base revision and provider/model settings
alongside each report. The runner records dataset hash and configured models,
not an immutable provider revision or actual model used on each request.
Retain logs separately for actual model, fallback and token attribution.

Use `--case NAME` (repeatable) to rerun specific failures. The optional
`--pause-seconds` adds a delay between cases, not between individual provider
attempts. Supply `--source-revision` and `--knowledge-revision` when known.
