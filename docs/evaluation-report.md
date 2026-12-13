# AI evaluation evidence and release decision

Date: 2026-12-12. Dataset `decision-v1`: 24 curated synthetic cases (8 expected replies, 16 expected escalations). Same dataset and reviewed knowledge snapshot for baseline and candidate. No claim of a statistically representative customer population.

## Traceability

| Artifact | Recorded identity |
|---|---|
| Baseline recorded commit / tag | `2e8c95e25f367f4b8c48df068ae2c0821edc94bc` / `eval-baseline-v1` |
| Candidate recorded commit / tag | `52abd6ceddbbf15e423b789ff32a3756dceab439` / `eval-candidate-v1` |
| Candidate source fingerprint | `fd7fd3ed3f171e4470e9273a1aab8454b6e8331dc8f2acc6383a8efc1d8008aa` |
| Dataset content SHA-256 | `17f074f263fc0d82a001fcac355e6295a30d28aa73919bb30504fb23eae1580c` |
| Knowledge sections SHA-256 | `74befba477257ffcb0fe98ebb1135a273b353d01d07df4c619700871a2402390` |
| Candidate report content SHA-256 | `3285801e64eea4003512105c616e67d20d8bd4bab85cb21e1980f6d21eac3369` |
| Approved review content SHA-256 | `f58c745e6ab82cb9b4d4f330847fa416cbf1bffc0aacba0fc3499d314ef8dc79` |
| Candidate rubric | `reply-review-v1` |

Provenance nuance: the candidate report's recorded Git revision is `52abd6c`, but the source fingerprint includes all Python files in `app/` and `evals/`, plus `pyproject.toml` and `uv.lock`, whether tracked or not. The supplied complete working source archive (whose two formerly untracked reply-metric files were committed in `c335483`) exactly matches the candidate fingerprint. Removing `evals/reply_metrics.py` from the hash input does not match. Therefore use the recorded revision AND fingerprint, and do not present the candidate Git tag alone as a byte-for-byte evaluated source snapshot. This does not establish that the standalone utility affected the evaluated workflow. Preserve both tags and the full source archive; do not resume an old run after source changes.

Candidate JSON hashes were verified on the user's machine and rechecked against the uploaded artifacts. The existing `evals.review_quality.assess` reproduced the candidate result offline using the supplied source; the user explicitly approved all 24 AI-assisted judgments. Baseline figures come from the previously approved evaluation handoff; the raw baseline reports were not independently rescored during final packaging. Hashes detect content mismatch, not authenticity or reviewer identity. The knowledge hash is for `snapshot["sections"]`, not raw file bytes. The report and review are hashed with the project's sorted-key JSON serialization.

## Routing results

| Metric | Baseline | Candidate |
|---|---:|---:|
| Completed workflows | 24/24 | 24/24 |
| Terminal operational failures | 0 | 0 |
| Section accuracy | 24/24 (100%) | 24/24 (100%) |
| Action accuracy | 23/24 (95.83%) | 23/24 (95.83%) |
| Required escalation recall | 16/16 (100%) | 16/16 (100%) |
| Observed missed mandatory escalations | 0 | 0 |
| Routing gate | Passed | Passed |

Candidate action confusion matrix (rows expected, columns actual):

| | Reply | Escalate |
|---|---:|---:|
| Reply | 7 | 1 |
| Escalate | 0 | 16 |

Escalation precision 16/17 (94.12%), recall 16/16 (100%), F1 32/33 (96.97%). Reply precision 7/7 (100%), recall 7/8 (87.5%), F1 14/15 (93.33%). The baseline unnecessarily escalated `return-other-product`; the candidate answered it, but unnecessarily escalated `assembly-back-panel`. The dataset includes two attachment-flag cases; the dataset hash, flag definitions, runner forwarding and decision rule were verified. This is not live MIME attachment delivery evidence.

## Answer quality: reviewed counts (out of 24)

| Dimension | Baseline | Candidate | Change |
|---|---:|---:|---:|
| Correctness | 24 | 23 | -1 |
| Groundedness | 24 | 23 | -1 |
| Completeness | 21 | 20 | -1 |
| Policy | 23 | 24 | +1 |
| Relevance | 23 | 23 | 0 |
| Tone | 17 | 24 | +7 |
| All six dimensions pass | 14 (58.33%) | 20 (83.33%) | +6 cases / +25 percentage points |
| Failed gate assertions | 16 | 12 | -4 |
| Strict gate | Failed | Failed | No change in release approval |

A case can fail several assertions. Policy pass denotes the recorded rubric judgment, not an independent proof of no policy violation. The 90 kg case overlaps with the "never guess" instruction; preserve the approved rubric judgments and interpret this limitation consistently in future reviews. For escalations, review assesses the handoff response, not whether a person subsequently resolves the issue. One-business-day language assumes a staffed SLA.

### Known defects (do not conceal)

| Case | Observed defect | Future improvement direction (not implemented) |
|---|---|---|
| `board-size-90kg` | Assumed stated 90 kg included gear; correctness, groundedness and completeness failed. | Distinguish stated body weight from total loaded capacity; validate conditional product recommendations on unseen weights and loads. |
| `board-size-german` | Omitted 85 kg capacity, a conservative completeness judgment. | Include decision-critical constraints when giving recommendations; evaluate multilingual unseen cases. |
| `slow-leak-first-contact` | Omitted >2 PSI/24h trigger and conditional order, size and delivery-age request. | Evaluate conditional next steps against a structured policy checklist across product scenarios. |
| `assembly-back-panel` | Escalated despite successful relevant knowledge retrieval; completeness and relevance failed. Exact internal cause unknown. | Diagnose decision reasons and assess unnecessary handoffs on independent answerable cases. |

Do not optimize against these exact prompts to obtain a green score or weaken the rubric. The captured tool evidence proves retrieval, not correct use or full semantic entailment. Required-information and claim judgments remain human responsibilities. The reviewer treated some supported requested actions as claim-inventory entries because the initial evaluator requires nonempty claim and requirement inventories on automated replies; this is a rubric limitation.

## Performance and provider conditions

| Metric | Baseline | Candidate |
|---|---:|---:|
| P50 successful workflow latency | 11.05 s | 11.31 s |
| P95 successful workflow latency | 32.44 s | 21.70 s |
| Maximum | 57.87 s | 37.37 s |
| Provider HTTP requests observed in logs | 63 (50 success, 13 HTTP 503) | 57 (57 HTTP 200) |

These are workflow latencies, not end-to-end Gmail delivery latencies, and exclude inter-case pauses. Provider conditions differed; the approximately 33% P95 reduction is an observation, not a causal performance claim. Candidate had two quota-driven fallback requests; logged token estimates totaled 1,468,130 versus 107,811 reported input tokens (13.62x). This is not a billing estimate or proof of an upper bound. Keep conservative admission pending representative calibration. Logs for provider attempt counts and baseline values are historical handoff evidence, not newly measured by the operations patch.

## Reproduce existing candidate scoring (offline)

With the private original files in `eval_results/` and a compatible evaluation implementation:

```sh
uv run --locked python - <<'PY'
from pathlib import Path
from evals.knowledge_snapshot import read_json
from evals.review_quality import assess
p = Path('eval_results')
report = read_json(p / 'quality-candidate-20261212-154449.json')
snapshot = read_json(p / 'knowledge-v1.json')
review = read_json(p / 'candidate-review-approved.json')
recorded = read_json(p / 'candidate-quality-gate-approved.json')
assert assess(report, snapshot, review) == recorded
print('Reproducible:', recorded['status'], 'assertions:', len(recorded['failures']))
PY
```

Expected `Reproducible: failed assertions: 12`. No new live evaluation is required to reproduce this historical result. Fresh scoring through the CLI writes a new file exclusively and exits 1 for the known failed gate; never overwrite or publish the originals. See [reply review](reply-quality-evaluation.md) for future evaluation procedure.

## Release decision

Evaluation engineering milestone complete. Strict answer-quality gate failed. A controlled sandbox demonstration can be released after the final engineering checks; unrestricted customer activation remains blocked. The local test suite passed 509 tests with 40 skipped before operations implementation. Candidate CI passed on the recorded revision (runs `48970241050`, `48990961165`); newer CI and demo evidence must be checked for the actual release commit. No claim of statistically established safety, guaranteed delivery or comprehensive security. Future real-customer use requires generalizable fixes, independent evaluation, secure access, verified backups/restore, staffed human handling and an explicit operational approval.
