# Durable delivery and reconciliation (Step 4B)

## Guarantees and scope

The existing events row is the delivery ledger. It is not a generic transactional outbox dispatcher: a prepared/uncertain delivery is never automatically resent. `prepare_delivery` commits the approved decision, sender, ticket, RFC Message-ID and original delivery-started fence before Gmail send. `confirm_delivery` records Gmail acceptance, the outgoing message and the ticket update atomically in PostgreSQL. Gmail acceptance is not proof of final recipient delivery or reading.

The poller first recovers expired leases, then schedules up to ten eligible review lookups and ten label repairs per cycle. It uses five-minute rescheduling and only finalizes review based on one exact outbound identity in the original thread, a SENT label, matching sender and matching normalized body. It does not use an empty result as evidence of non-delivery. Gmail may rewrite Message-ID, change formatting, move a reply to another thread or hide/remove messages. Those cases remain unresolved. Legacy review rows without an outbound identifier are excluded from automatic reconciliation.

The existing single sequential poller is the supported topology. Ticket authorization rejects a second prepared delivery while a prior delivery or its labels are unresolved. This is not full multi-worker thread serialization: an independently prepared AI context can become stale, and Gmail cannot enforce a PostgreSQL fencing token. Do not enable concurrent workers until separately validated. The database event id used for monotonic ticket updates is registration order, not Gmail message chronology. The new foreign key intentionally restricts ticket deletion until dependent delivery records are handled according to a retention policy.

## Deployment order

1. Stop every poller. Back up the remote database and verify the linked project.
2. Validate the migration against disposable PostgreSQL in CI first.
3. Apply the new migration remotely before starting this code. Do not edit old migrations.
4. Keep the poller stopped until controlled sandbox email testing in Step 4C. Do not downgrade to the old sending path after new delivery intents exist.

## Read-only operator checks

```sql
SELECT gmail_message_id, status, review_reason, delivery_started_at,
       outbound_message_id, outbound_gmail_id, reconcile_after,
       delivery_review_closed_at
FROM public.events
WHERE status = 'review'
ORDER BY created_at;
```

```sql
SELECT gmail_message_id, outbound_gmail_id, delivery_confirmed_at, label_retry_after
FROM public.events
WHERE status = 'processed' AND outbound_message_id IS NOT NULL
  AND labels_applied_at IS NULL;
```

Do not export approved replies or customer data to public logs. For uncertain outcomes, stop all pollers and ensure no pending send is still in flight. Inspect the intended thread, Sent mailbox, exact Message-ID and the approved reply privately. If the customer requires manual handling, perform that handling and apply `needs-human` and `ai-processed` to the original incoming message as appropriate. Only then record closure:

```bash
uv run python -m scripts.close_delivery_review INCOMING_GMAIL_ID \
  --note 'Operator investigated and handled case manually' \
  --confirm-manual-handling
```

Closure keeps the event in review with an audited closure timestamp and note; it neither asserts that the original send succeeded nor enables an automatic resend. It releases the new ledger's same-ticket pending-delivery guard. Legacy review records are still not automatically resent. Never clear delivery_started_at or reset a review event to failed to retry a send.

## Tests and remaining verification

Offline tests cover the pipeline's ordering, lost claims, transport ambiguity, message identity and positive-only reconciliation. Isolated database tests cover persisted payload, transaction rollback, worker expiry, repeat confirmation, blocking unresolved tickets, durable label repair, legacy records and manual closure. Live Gmail Message-ID preservation, response receipt/thread matching, label visibility and end-to-end crash-recovery testing are still required in a controlled mailbox. Operation-wide deadlines, synchronous I/O isolation and deployment/monitoring remain Step 4C or later.

Step 4C implementation and controlled verification instructions: [Worker execution](worker-execution.md).
