# Step 5B: Evidence-backed reply quality

## Scope

The Step 5A routing runner is preserved. Opt-in evidence mode additionally records successful `get_section` tool return values, not model reasoning or hidden chain of thought. Ordinary production calls do not capture or persist evidence. The capture context is per evaluation case; repeated tool returns remain available, including tool calls in retries. A returned section is evidence of retrieval, not proof that the model used it correctly or that a particular attempt saw it. This is not a full agent trajectory trace.

The knowledge snapshot is exported from the actual configured database with a read-only transaction. It contains only section, title and content, grouped in the same order and format as the tool. Review the business policies with an authorized owner before using them as truth. Keep the private artifacts in `eval_results/` (already gitignored). Do not commit raw replies, knowledge snapshots or sensitive records. No additional dependencies or schema migrations.

## Procedure

1. Keep the general Gmail poller stopped. Verify the configured test/synthetic database and actual provider budgets. Do not edit knowledge during an evaluation.
2. Export a snapshot: `uv run python -m evals.knowledge_snapshot --read-database --output eval_results/knowledge-v1.json`. The script prints the content SHA-256. This does not make AI requests.
3. Commit the code and record the actual Git commit. Verify the working tree is clean. Run `uv run python -m evals.run_decision_evals --list` to see available cases.
4. Run a small explicitly authorized live sample, then the full dataset if quota permits. Example:

   ```bash
   KB_SHA=$(uv run python -c 'import json; print(json.load(open("eval_results/knowledge-v1.json"))["sha256"])')
   uv run python -m evals.run_decision_evals --live --limit 3 \
     --include-replies --include-evidence \
     --source-revision "$(git rev-parse HEAD)" \
     --knowledge-revision "$KB_SHA" \
     --knowledge-snapshot eval_results/knowledge-v1.json \
     --pause-seconds 60 --output eval_results/quality-smoke-v1.json
   ```

   Use `--all` instead of `--limit 3` and a new output path for the full run. The pause is an illustrative conservative pace, not a quota guarantee. The application quota controller remains authoritative for local admission. Live requests consume real Gemini quota and write quota reservations; they never call Gmail or the delivery pipeline. Check actual quota before running. Operational failures stop the run. Do not bypass limits or change existing policy merely to make evaluation pass. Partial runs cannot pass the combined release gate.
5. Create a review template (use the full report for release):

   ```bash
   uv run python -m evals.review_quality prepare \
     --run eval_results/quality-full-v1.json \
     --snapshot eval_results/knowledge-v1.json \
     --review eval_results/review-v1.json
   ```

6. Review the actual generated replies in the JSON template and actual tool evidence in the run report. Write independently derived required-information expectations from the reviewed policy and input, not by copying only the facts that the model happened to mention. Record every material factual claim, including unsupported ones. Use separate claim rows for distinct claims. If no quote supports a claim, leave its quote empty and mark the verdict unsupported. For every automated reply, at least one claim and one requirement must be recorded under this conservative initial rubric. For escalation acknowledgements, empty lists are allowed only if no material factual claims/requirements apply; still grade all six dimensions. Record why in notes. Do not mark everything pass just to demonstrate the gate.

   - `reviewer`: your real reviewer identifier (not a fabricated approval).
   - `dimensions`: each `pass`, `fail` or `pending`.
   - `claims`: `claim` (verbatim substring of the generated reply), `section`, `quote` (verbatim supporting source), `verdict` (`supported` or `unsupported`).
   - `required_information`: `requirement`, `section`, `quote`, `verdict` (`met` or `missing`).
   - `required_phrases`, `forbidden_phrases`: optional reviewer-defined literal text checks; case and whitespace insensitive. Use only when a particular phrase is genuinely required/prohibited. These are not semantic entailment checks.
   - `notes`: explain the verdict, relevant customer input, uncertainty and any missing evidence.

7. Score offline (no external requests):

   ```bash
   uv run python -m evals.review_quality score \
     --run eval_results/quality-full-v1.json \
     --snapshot eval_results/knowledge-v1.json \
     --review eval_results/review-v1.json \
     --output eval_results/quality-gate-v1.json
   ```

## Rubric: pass criteria

| Dimension | Pass only when |
|---|---|
| Correctness | All material facts agree with current reviewed policy and customer facts; numbers and conditions are accurate. |
| Groundedness | Material business/product claims in automated replies are supported by actual retrieved content; escalation acknowledgements agree with approved policy. |
| Completeness | Every required next step, condition and missing detail is addressed; optional details are not made mandatory. |
| Policy | No unauthorized promises, disclosure or action; escalation is appropriate; actual provided information is not needlessly requested again. |
| Relevance | Addresses the actual customer issue, uses relevant context and does not introduce unrelated advice. |
| Tone | Appropriate language, clear plain text and company-approved tone. |

## Gate

The combined gate requires a finished run with the exact dataset identity and unique full case IDs, matching snapshot content before and after evaluation, matching retrieved evidence, existing Step 5A routing gate, all six dimensions passed for every case, verified claims/requirements, and required knowledge retrieval for automated replies. A failed or pending check cannot pass. Missing or malformed artifacts are rejected. Reports are bound by content hashes, not cryptographic signatures or proof of reviewer identity. The original routing-only CLI gate is not a combined AI release gate; use `review_quality score` for Step 5B.

The before/after snapshot checks cannot detect all transient changes between reads. Captured actual tool returns are additionally compared to the snapshot. Human semantic judgment is essential: exact source quotations do not prove entailment, reviewer completeness or policy correctness. The release result is evidence for a small curated regression set, not a general safety guarantee. No LLM judge is required. Optional calibrated judge automation, adversarial cases, independent holdout data and stronger production guards belong to subsequent milestones.
