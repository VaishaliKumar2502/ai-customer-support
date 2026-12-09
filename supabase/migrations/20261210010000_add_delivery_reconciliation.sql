-- Extend the existing event ledger; legacy ambiguous sends remain manual review.
ALTER TABLE public.events
    ADD COLUMN outbound_message_id text UNIQUE,
    ADD COLUMN delivery_ticket_id bigint REFERENCES public.tickets(id) ON DELETE RESTRICT,
    ADD COLUMN delivery_sender text,
    ADD COLUMN delivery_decision jsonb,
    ADD COLUMN outbound_gmail_id text UNIQUE,
    ADD COLUMN delivery_confirmed_at timestamptz,
    ADD COLUMN reconcile_after timestamptz,
    ADD COLUMN labels_applied_at timestamptz,
    ADD COLUMN label_retry_after timestamptz,
    ADD COLUMN delivery_review_closed_at timestamptz,
    ADD COLUMN delivery_review_note text,
    ADD CONSTRAINT events_delivery_review_closure_check CHECK (
        (delivery_review_closed_at IS NULL AND delivery_review_note IS NULL)
        OR (delivery_review_closed_at IS NOT NULL AND delivery_review_note IS NOT NULL
            AND status = 'review')
    ),
    ADD CONSTRAINT events_delivery_payload_check CHECK (
        outbound_message_id IS NULL OR (
            delivery_started_at IS NOT NULL AND delivery_ticket_id IS NOT NULL
            AND delivery_sender IS NOT NULL AND delivery_decision IS NOT NULL
        )
    ),
    ADD CONSTRAINT events_delivery_receipt_check CHECK (
        (outbound_gmail_id IS NULL AND delivery_confirmed_at IS NULL)
        OR (outbound_gmail_id IS NOT NULL AND delivery_confirmed_at IS NOT NULL
            AND outbound_message_id IS NOT NULL AND status = 'processed')
    );

ALTER TABLE public.tickets ADD COLUMN last_delivery_event_id bigint;

CREATE INDEX events_delivery_review_due_idx
    ON public.events (reconcile_after, id)
    WHERE status = 'review' AND outbound_message_id IS NOT NULL
        AND delivery_review_closed_at IS NULL;
CREATE INDEX events_delivery_labels_due_idx
    ON public.events (label_retry_after, id)
    WHERE status = 'processed' AND outbound_message_id IS NOT NULL
        AND labels_applied_at IS NULL;
CREATE INDEX events_delivery_ticket_pending_idx
    ON public.events (delivery_ticket_id)
    WHERE outbound_message_id IS NOT NULL AND labels_applied_at IS NULL
        AND delivery_review_closed_at IS NULL;
