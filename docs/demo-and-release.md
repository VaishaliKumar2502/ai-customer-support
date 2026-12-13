# Controlled demo and release checklist

> **Current portfolio snapshot:** see [portfolio release evidence](portfolio-release.md) for the December 13 implementation, revision-specific metrics and controlled pre-release instructions. The historical live-demo and stricter release checklist below remain for further validation; they are not prerequisites for the credential-free portfolio pre-release.

## Demonstration goal

Show a reproducible AI engineering and QA system in a few minutes: offline checks, explicit sandbox input, structured routing, durable delivery, visible operational state and honest evaluation results. The strict answer-quality gate failed, so this is not approval for autonomous real-customer operations.

## Demo sequence

1. Start the credential-free [dashboard](deployment.md) and show Overview (30 seconds). Explain the distinction between the latest terminal-reported full routing runs, earlier diagnostics and the historical semantic review (83.33% versus 95.83% action accuracy in the reviewed candidate); open the historical case explorer and show the actual reply excerpt and retrieved policy (60 seconds). Show Architecture and explain why a database transaction cannot atomically commit a Gmail send (45 seconds).
2. Show the CI workflow for the exact release commit (30 seconds): offline tests, PostgreSQL integration and the container smoke check. Explain why network calls are blocked in unit tests.
3. For a prepared local synthetic database, start the explicit live operations mode as described in [operations](portfolio-operations.md). Show the Live operations tab (30 seconds), then Swagger UI if requested. The UI works in replay without a database; do not make the interview dependent on an external service.
4. If a controlled synthetic delivery has not already been verified on the relevant workflow revision, use the existing smoke runner once in normal mode. Use dedicated test-only Gmail OAuth credentials, two test mailboxes you control, and a separate synthetic database. Keep every ordinary poller stopped. Verify budget and billing before the test; real provider calls consume variable quota. The runner checks the selected message ID, sandbox subject, participants, account and outgoing MIME recipient; it does not scan the inbox or resend ambiguous deliveries. The operator must independently verify that the database is the dedicated sandbox; the confirmation flag is not a database identity guarantee.
5. From the second test mailbox, send a fresh message to the support test account with a unique subject such as `[AI-SANDBOX] portfolio-normal-001`. Use a synthetic support question that is easy to verify, e.g. `The pump was missing from the box. What should I do?` (no order number). Find the exact Gmail API ID, not the RFC Message-ID or thread ID, using a narrowly scoped Gmail messages.list query for the unique subject and sender. Require exactly one match; no broad inbox scan. If you need a lookup helper, the command below uses the existing Gmail client and verifies the account before any label creation. Replace the three quoted arguments with your two test addresses and exact subject before running.

```sh
uv run --locked python - 'SUPPORT_TEST_ADDRESS' 'SECOND_TEST_ADDRESS' '[AI-SANDBOX] portfolio-normal-001' <<'PY'
import sys
from email.utils import parseaddr
from app.gmail import Gmail, get_headers
support, recipient, subject = sys.argv[1:]
if not subject.startswith('[AI-SANDBOX] ') or '"' in subject:
    raise SystemExit('Invalid sandbox subject')
if support.casefold() == recipient.casefold() or any(
    '@' not in value or parseaddr(value)[1] != value
    or any(c.isspace() or c == '"' for c in value)
    for value in (support, recipient)
):
    raise SystemExit('Provide two distinct plain sandbox addresses')
gmail = Gmail(expected_address=support)
try:
    result = gmail.users.messages().list(
        userId='me', q=f'in:inbox from:{recipient} subject:"{subject}"', maxResults=2
    ).execute(num_retries=0)
    matches = result.get('messages', [])
    if len(matches) != 1 or result.get('nextPageToken'):
        raise SystemExit('Expected exactly one matching synthetic message')
    message_id = matches[0]['id']
    headers = get_headers(gmail.get_message(message_id))
    if (headers.get('subject') != subject
            or parseaddr(headers.get('from', ''))[1].casefold() != recipient.casefold()
            or parseaddr(headers.get('to', ''))[1].casefold() != support.casefold()):
        raise SystemExit('Exact subject or participants do not match')
    print('Gmail API message ID:', message_id)
finally:
    gmail.close()
PY
```

The lookup does not send mail; the existing Gmail constructor may create the two workflow labels in the verified support test mailbox. The smoke runner itself checks the full selected conversation and refuses to send on mismatched identities. Keep the ID private.

Run the following only after replacing placeholders with the dedicated addresses and selected ID:

```sh
uv run --locked python -m app.sandbox_smoke \
  --account SUPPORT_TEST_ADDRESS \
  --recipient SECOND_TEST_ADDRESS \
  --message-id INCOMING_API_ID \
  --mode normal --confirm-sandbox
```

Expected (not a claim of an executed final smoke):

```text
Event status: processed
Outbound identity recorded: True
Gmail receipt recorded: True
Labels applied: True
Sandbox smoke test: PASSED
```

Verify that the second mailbox received exactly one reply/acknowledgement and that it is appropriate to the synthetic question. Compare `/ops/summary` before and after. A successful smoke does not approve the whole AI quality gate. If the runner fails, do not repeat send mode for the same message or reset the event. Inspect the ledger and existing recovery procedures. In ambiguous delivery, reconcile only from positive evidence. The optional lost-receipt simulation is described in [worker execution](worker-execution.md); reuse prior verified evidence rather than repeating a live send solely for a larger demo.

## Release evidence

Historical verification (not final patch verification):

- 509 offline tests passed, 40 skipped; Ruff passed, 75 files formatted; database source checksum matched. The offline suite ran with the two standalone reply-metrics files present.
- Candidate-revision GitHub Actions successful runs: `48970241050` and `48990961165`.
- Reply metrics and tests subsequently committed as `c335483`; evaluation tags remain unchanged.
- Candidate offline scoring reproduced, all 24 review judgments approved, strict gate failed.

Final release checklist — complete only after observing evidence. This is a reusable checklist, not a claim that these checks have already passed:

- [ ] Final source changes inspected; no secrets or raw private artifacts staged.
- [ ] Ruff lint and formatting, syntax and offline regression passed on release source.
- [ ] All three CI jobs passed for the actual intended release commit: offline tests, PostgreSQL integration (including aggregate counts), and container/dashboard smoke.
- [ ] Replay dashboard works without credentials; liveness 200, readiness/summary 503 disabled. Live mode liveness/readiness/summary HTTP 200 against intended synthetic database; aggregate counts plausible, no customer contents exposed.
- [ ] Controlled delivery evidence recorded (or identify prior equivalent verified workflow revision), one observed recipient message, receipt and labels recorded.
- [ ] Read-only API kept local; all general pollers and real customer automation remain stopped.
- [ ] Evaluation report preserved with strict quality failure and all known limitations.
- [ ] Release commit, final verification date, test counts, CI run ID and safe demo outcome recorded in the GitHub release notes.

Final evidence template (copy into the GitHub release notes and fill from actual results after verification):

| Item | Observed result |
|---|---|
| Verification date / intended commit | Record actual date and full commit |
| Offline tests passed / skipped / failed | Record actual result |
| CI run ID / unit, integration and container job conclusions | Record actual result |
| API endpoint statuses | Record actual result |
| Sandbox smoke evidence or prior verified workflow reference | Record actual result |
| Working tree and private artifact checks | Record actual result |

Do not publish private raw logs or data. Public evidence may include aggregate counts and a redacted screenshot of the controlled demo. Record final results in the GitHub release notes rather than editing this checklist after tests, so no extra source commit is needed solely to record its CI run ID. If the source changes before tagging, verify the intended release revision.

## GitHub release

After all checks above are complete and the intended branch has been reviewed/merged according to the repository workflow, verify `git status --short`, `git branch --show-current`, `git rev-parse HEAD` and CI for that exact commit. Do not force-move existing tags. Check `git tag --list v1.0.0` and `git ls-remote --tags origin 'v1.0.0' 'v1.0.0^{}'` first. If absent, create and push the annotated tag:

```sh
git tag -a v1.0.0 -m "Controlled AI customer support portfolio release"
git push origin v1.0.0
```

Create a GitHub Release for the existing tag with title `v1.0.0 — Controlled AI Customer Support Portfolio`. Leave the release and its tag uncreated until the checklist is complete. If publishing an earlier snapshot for discussion, label it as an unverified pre-release with a different tag. Describe the curated evaluation, successful engineering tests, known four quality defects and restricted deployment scope. The Git tag is a repository milestone, not a Python package publishing version. A version tag does not authorize unattended customer replies.

## Next improvements (not part of this release)

Prioritize [bounded quality remediation](quality-remediation.md), independent holdout/adversarial cases, verified human escalation SLA, authenticated deployment, and data retention/backup restoration. Replace the checked-in worker-startup block only in a separately approved production release. Scale-dependent changes (distributed workers, queue service, vector search, separate cache or hosted metrics) require measured need first.
