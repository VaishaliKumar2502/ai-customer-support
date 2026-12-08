
-- Durable ownership of claimed email events.

ALTER TABLE public.events

ADD COLUMN claim_token UUID,

ADD COLUMN lease_expires_at TIMESTAMPTZ;


-- Existing processing events were created without leases.
-- Their delivery outcome must not be assumed.

UPDATE public.events
SET
    status = 'review',
    review_reason = 'legacy-claim-outcome-unknown'
WHERE status = 'processing';


-- Find abandoned claims efficiently.

CREATE INDEX events_expired_lease_idx

ON public.events (lease_expires_at)

WHERE status = 'processing';


-- Efficient discovery of retryable failed events.

CREATE INDEX events_failed_retry_idx

ON public.events (created_at, id)

WHERE status = 'failed';


-- Efficient quota history retention cleanup.

CREATE INDEX IF NOT EXISTS ai_quota_attempts_cleanup_idx

ON public.ai_quota_attempts (admitted_at);
