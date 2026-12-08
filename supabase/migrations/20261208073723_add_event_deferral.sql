
-- Allow temporary technical deferral of emails.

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
        'deferred'
    )
);


-- Scheduling information for deferred events.

ALTER TABLE public.events

ADD COLUMN next_attempt_at TIMESTAMPTZ,

ADD COLUMN deferred_reason TEXT,

ADD COLUMN deferral_count INTEGER
    NOT NULL DEFAULT 0
    CHECK (deferral_count >= 0),

ADD COLUMN last_deferred_at TIMESTAMPTZ;


-- Deferred events must have a scheduled retry.

ALTER TABLE public.events
ADD CONSTRAINT events_deferred_schedule_check
CHECK (
    status <> 'deferred'
    OR next_attempt_at IS NOT NULL
);


-- Efficient lookup of eligible deferred messages.

CREATE INDEX events_deferred_due_idx

ON public.events (next_attempt_at)

WHERE status = 'deferred';
