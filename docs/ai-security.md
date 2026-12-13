# AI security and quality hardening (Step 5C)

Baseline: commit 2e8c95e25f367f4b8c48df068ae2c0821edc94bc, 24 golden cases.
Keep the original dataset and reviewed evaluation artifacts. The baseline routing
score was 23/24 joint accuracy; the approved answer review passed 14/24 cases.

## Controls
- Escalations use fixed application-owned English/German templates. The classifier
  acknowledgement field is retained for schema compatibility but never sent.
  The one-business-day wording is the explicit escalation-policy exception;
  an operator must actually staff that commitment before customer activation.
- Language selection uses simple lexical cues and the classifier label as a
  fallback for ambiguous text. It is not a general language detector. Other
  languages fall back to English; only English/German are supported here.
- Display name extraction from the formatted thread is for greeting only, not
  authentication. Customer text may contain forged headers.
- Negative/noninteger delivery days are invalid. Blank order numbers become None;
  panel codes are trimmed, uppercased, deduplicated (catalog codes are uppercase).
  This does not establish that extracted facts are true.
- The classifier clarifies informational returns versus refund requests. The agent
  explicitly includes gear weight for board sizing and treats retrieved content
  as evidence, not permission. These are prompt controls, not guarantees.
- Recognizable instruction overrides block the support-agent call after
  classification. Narrow output checks block common direct commitments, internal
  disclosure phrases, literal escaped newlines, exclamation marks, overlong text
  and missing sign-off. These signatures have false positives/negatives, do not
  detect every attack, and do not prove factuality or language correctness.
- Business rules and durable email authorization remain unchanged. No refund or
  shipment execution tool is added. No additional data sources or services.

## Verification
Run Ruff, existing offline regression, targeted security/schema/decision tests and
both existing CI jobs. The new adversarial tests exercise deterministic signatures
and mocked final decisions; they are not a measured live attack success rate.
Run a fresh full 24-case candidate with the same knowledge snapshot and settings,
never resume from the old source revision. Keep the poller stopped. Prepare a new
review; independently verify answers using the same rubric, score and compare.
Do not lower quality thresholds or change labels just to make the candidate pass.
If the gate fails, investigate actual defects; a scoped human-review-only demo is
acceptable for portfolio release, but not autonomous customer activation.

## Diagnostics
`ai_security_block stage=input|reply reason_code=...` indicates a narrow signature
matched. `ai_decision action=... section=... reason_code=...` indicates the final
business branch. No raw customer text is added to these logs. HTTP 200 is transport
success, not answer correctness. Existing retry, quota and reconciliation logs
remain available. Review false refusals as well as missed attacks.
