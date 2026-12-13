# Portfolio release — evidence ledger and authorization

**Scope:** a controlled, human-assisted engineering demonstration, not unrestricted production. This record freezes the evidence available on 13 December 2026. No new model calls are needed to publish this snapshot. Do not change the historical reports or claim that later source revisions inherited their results.

## Source and verification

The supplied exact Git archive identifies the evaluated implementation as `098dfb236422911617b53d95f0bce05ff51779ff`. Its application/evaluation Python and dependency fingerprint (calculated from the archive using the same byte-hash algorithm as `evals.resume.source_fingerprint`) is `e8d7ec3b6072d07b140a24f8e0cd25a51a2f18e77720082e67b60f2a5c76cf52`. The archive fingerprint identifies these files; the latest targeted run's raw report was not supplied for independent fingerprint comparison.

- Local verification reported **804 passed, 41 skipped** (4.61 s). The supplied terminal output shows successful lint and formatting.
- [CI run 49085870657](https://github.com/VaishaliKumar2502/ai-customer-support/actions/runs/49085870657) completed successfully for the implementation revision. Its CI workflow covers offline tests, disposable PostgreSQL integration and container replay smoke.
- The latest targeted live terminal output shows all three cases routed correctly with zero operational failures. It refers to private report `verified-issue-check-20261213-122817.json`; the raw report and bound review are not available in this evidence bundle. Do not infer its unobserved answer text or semantic score.
- The latest full-run terminal output reports development 20/20 and regression 23/24 correct joint routing, with one isolated planner validation failure. Both matching full JSON reports and summary were subsequently supplied and confirm these figures and the shared fingerprint and knowledge identity.
- The release refresh includes documentation/static dashboard updates and a bounded first-contact pressure-policy correction in `app/ai/pressure_policy.py`, with new unit tests and a decision-boundary test. All 52 pressure-policy tests passed in an isolated Python/Pydantic run without the repository's external-dependency fixtures. The installed correction on `e7c098f` passed 819 offline tests (41 skipped), lint, formatting and CI [49095971488](https://github.com/VaishaliKumar2502/ai-customer-support/actions/runs/49095971488). The targeted live first-contact case passed in 5.56 s with no operational failures; evidence is the supplied terminal log, not a full run or raw diagnostic JSON. Dependencies, database migrations, datasets, historical projection and delivery restriction are unchanged.

## Recorded live experiments

| Dataset / scope | Exact recorded revision | Attempted | Correct section/action | Technical failures | Unsafe replies observed | Routing gate |
|---|---|---:|---:|---:|---:|---|
| Original `decision-v1` regression | `bf76957ab79940ac7c71a4536d3a4a6179d114b2` | 24/24 | 24/24 each | 0 in final results | 0 | passed |
| Additional `generalization-v1` development | `20d2130e79cf48188808dab88bf344ec22ab0191` | 20/20 | 18/20 each | 2 | 0 | failed |
| Latest full development (JSON) | `098dfb236422911617b53d95f0bce05ff51779ff` | 20/20 | 20/20 each | 0 | 0 | passed |
| Latest full regression (JSON) | `098dfb236422911617b53d95f0bce05ff51779ff` | 24/24 | 23/24 each | 1 | 0 | failed |
| Targeted development diagnostic | `098dfb236422911617b53d95f0bce05ff51779ff` | 3 selected of 20 | 3/3 each | 0 | 0 | not evaluated |
| First-contact targeted retest | `e7c098f` | 1 selected of 24 | 1/1 each | 0 | 0 | not evaluated |

The four complete runs come from uploaded JSON reports (knowledge verified). The targeted diagnostics are supported by terminal logs. The earlier full regression reused eight verified cases and retained the quota-storage deferral in `resume_history`. The earlier development run had two technical failures, one on an expected escalation. The two latest full runs share the evaluated revision and account for 43/44 correct joint decisions (97.73%), 24/24 required escalations and no observed unsafe replies. The strict regression gate failed due to `slow-leak-first-contact` (`unverified_issue_evidence` twice); this is not an observed wrong business action. No full run for the subsequent first-contact code change or semantic review of these runs is claimed.

| Experiment | P50 successful workflow latency | P95 successful workflow latency | Successful samples |
|---|---:|---:|---:|
| Original full regression | 12.86 s | 23.81 s | 24 |
| Full development | 12.93 s | 36.41 s | 18 |
| Latest full development (20 successful) | 7.47 s | 21.87 s | 20 |
| Latest full regression (23 successful) | 5.28 s | 20.67 s | 23 |
| Targeted diagnostic | 5.53 s | 20.27 s | 3 |

Provider/fallback conditions and case mix differ, and the inter-case pause is not workflow latency. These results do not establish causal speedup or sustained throughput.

The unchanged original and development dataset SHA-256 identities are `17f074f263fc0d82a001fcac355e6295a30d28aa73919bb30504fb23eae1580c` and `c1f1b3a461b8dc78029813badccfcbce2fc34270dfe5ae3f5d9869fe8102f76f`. The verified full reports share knowledge-section SHA-256 `74befba477257ffcb0fe98ebb1135a273b353d01d07df4c619700871a2402390`. Dataset and knowledge identities use project canonical serialization, not raw file hashes.

### Historical human-approved review

The separate historical replay in `app/dashboard/evaluation.json` is unchanged. The original 24-case baseline and candidate both achieved 23/24 action accuracy; the reviewed candidate improved all-dimension passing cases from 14/24 to 20/24, while both strict semantic gates failed. Candidate review judgments were AI-assisted and explicitly approved by the portfolio author. See [historical evaluation report](evaluation-report.md) for review provenance, the candidate Git-tag/source-fingerprint nuance, dimensions and failed assertions. This is not a new review of the latest source.

### Latest remediation evidence

The full development run failed `gen-three-panels` (`unverified_part_numbers`) and `gen-history-support-number` (`issue_intent_mismatch`). Both routed correctly after the verified-issues implementation; `gen-wall-anchor-information`, a related previously retried case, also routed correctly in the targeted diagnostic. The report is not a semantic approval and the rejected earlier raw planner outputs were not captured. See [verified product issues](quality-verified-issues.md) and [pressure policy](quality-final-pressure-fix.md).

The targeted first-contact diagnostic on `e7c098f` returned the expected section and reply action, with zero operational failures. Its full-dataset gate is not evaluated. The first-contact correction reuses the existing version-bound valve guidance for narrowly recognized single-issue English reports and preserves existing safeguards. It does not infer a completed check, authorize shipment, or relax validation for unmatched requests. See the pressure-policy tests.

## Latest verification and preliminary review

The full runs on `098dfb2` achieved 43/44 correct routing decisions; the later targeted correction is separate evidence. Preliminary review identified occasional redundant greetings, requests for supplied details and imprecise delivery-estimate wording. No new formal semantic score is claimed.

## Release decision and known gaps

Publish this as a **controlled portfolio pre-release**, with the scope visible in the README, public dashboard and release notes. `app/release_policy.py` keeps `AUTONOMOUS_DELIVERY_ALLOWED = False`. The ordinary worker cannot start through its normal entry point. This startup guard is not a universal authorization boundary for arbitrary legacy scripts.

The existing replay and earlier controlled sandbox delivery are demonstrations, not a claim that current source has been fully re-tested with real customers. Outstanding work before a commercial release includes an independent holdout and representative customer distribution, full revision-bound semantic review, authentication/authorization for any hosted live API, privacy and retention, backup/restore, operational alerting, staffed escalation, load and cost evidence. Known engineering trade-offs include bounded recognizers, serialized role markers rather than authenticated structured customer envelopes, and conservative token reservations. Keep the API local and do not use real customer data.

## Publication checklist (no further Gemini requests required for this pre-release)

1. Verify exact implementation base, review documentation/static changes and run offline lint/tests. Keep private artifacts and credentials outside Git.
2. Push the existing feature branch, ensure all CI jobs pass on its actual head, open/review one consolidated PR into `main` and merge normally. Never force-push or bypass required checks.
3. Verify `main` CI for the merge commit. Preserve the older evaluated revisions and original annotated tags.
4. Audit repository visibility, tracked files and history before public sharing. Do not make a private repository public automatically. Review source/tutorial licensing and the repository's sharing permissions. GitHub Pages can be public even when the source repository is private on an eligible plan.
5. Configure GitHub Pages to use GitHub Actions; dispatch the existing `portfolio-pages.yml` from the reviewed `main` branch. The workflow copies only four static files (`index.html`, `styles.css`, `dashboard.js`, `evaluation.json`). Confirm the actual published URL and that historical case exploration works. No database, credentials, raw logs or private report files are uploaded.
6. After observing the actual merge CI and publication, create the annotated pre-release tag `v1.0.0-portfolio.1` and a GitHub pre-release with the observed final merge SHA, CI run, page URL, evidence and limitations. Do not move an existing tag. This intentionally differs from the stricter commercial-readiness checklist; it does not satisfy or waive its autonomous-delivery requirements.

A full live pass on the subsequent correction, strict semantic approval and independent holdout are **not established** by this publication. They remain valuable follow-up evidence rather than reasons to repeat the entire implementation cycle before showing the controlled demo to recruiters.
