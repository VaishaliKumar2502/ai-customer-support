
-- Extend event states with a manual-review state.

ALTER TABLE public.events
DROP CONSTRAINT events_status_check;

ALTER TABLE public.events
ADD CONSTRAINT events_status_check
CHECK (
    status IN (
        'processing',
        'processed',
        'skipped',
        'failed',
        'deferred',
        'review'
    )
);


-- Record when an external email delivery may have started.

ALTER TABLE public.events

ADD COLUMN delivery_started_at TIMESTAMPTZ,

ADD COLUMN review_reason TEXT;


-- Preserve potentially ambiguous legacy events.
-- These events were created before delivery protection
-- existed, so their delivery outcome cannot be assumed.

UPDATE public.events

SET
    status = 'review',
    review_reason = 'legacy-delivery-outcome-unknown'

WHERE status IN (
    'processing',
    'failed'
);


-- Support a manual-review queue.

CREATE INDEX events_review_idx

ON public.events (created_at)

WHERE status = 'review';
