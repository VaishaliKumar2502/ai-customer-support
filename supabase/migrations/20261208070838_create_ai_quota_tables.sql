
-- Persistent state for each model quota.

CREATE TABLE public.ai_quota_state (
    namespace TEXT NOT NULL,
    model_id TEXT NOT NULL,

    cooldown_until TIMESTAMPTZ,

    PRIMARY KEY (namespace, model_id)
);


-- One record per admitted model attempt.
-- Failed or cancelled attempts are conservatively retained.

CREATE TABLE public.ai_quota_attempts (
    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,

    namespace TEXT NOT NULL,
    model_id TEXT NOT NULL,

    admitted_at TIMESTAMPTZ NOT NULL
        DEFAULT clock_timestamp(),

    input_tokens INTEGER NOT NULL
        CHECK (input_tokens >= 0),

    FOREIGN KEY (namespace, model_id)
        REFERENCES public.ai_quota_state (
            namespace,
            model_id
        )
);


-- Supports rolling-window and daily quota queries.

CREATE INDEX ai_quota_attempts_lookup_idx
ON public.ai_quota_attempts (
    namespace,
    model_id,
    admitted_at
);


-- Supports periodic cleanup.

CREATE INDEX ai_quota_attempts_cleanup_idx
ON public.ai_quota_attempts (
    admitted_at
);


-- Prevent public Supabase API clients from accessing
-- quota-management tables without authorization.

ALTER TABLE public.ai_quota_state
ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.ai_quota_attempts
ENABLE ROW LEVEL SECURITY;


CREATE FUNCTION public.reserve_ai_quota(
    p_namespace TEXT,
    p_model_id TEXT,
    p_input_tokens INTEGER,
    p_rpm INTEGER,
    p_tpm INTEGER,
    p_rpd INTEGER,
    p_window_seconds DOUBLE PRECISION
)
RETURNS TABLE (
    admitted BOOLEAN,
    reason TEXT,
    retry_after DOUBLE PRECISION
)
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = public, pg_temp
AS $$
DECLARE
    v_now TIMESTAMPTZ;
    v_window_start TIMESTAMPTZ;

    v_day_start TIMESTAMPTZ;
    v_next_day TIMESTAMPTZ;
    v_pacific_date DATE;

    v_cooldown TIMESTAMPTZ;

    v_minute_requests BIGINT;
    v_minute_tokens BIGINT;
    v_daily_requests BIGINT;

    v_oldest_attempt TIMESTAMPTZ;
BEGIN

    -- Reject invalid admission parameters.

    IF p_input_tokens IS NULL
       OR p_input_tokens < 0
       OR p_rpm IS NULL
       OR p_rpm < 1
       OR p_tpm IS NULL
       OR p_tpm < 1
       OR p_rpd IS NULL
       OR p_rpd < 1
       OR p_window_seconds IS NULL
       OR p_window_seconds <= 0
    THEN
        RAISE EXCEPTION 'Invalid quota configuration';
    END IF;


    -- A single request cannot exceed the entire
    -- configured input-token budget.

    IF p_input_tokens > p_tpm THEN

        RETURN QUERY
        SELECT FALSE,
               'request-too-large'::TEXT,
               NULL::DOUBLE PRECISION;

        RETURN;

    END IF;


    -- Ensure a shared state row exists.

    INSERT INTO public.ai_quota_state (
        namespace,
        model_id
    )
    VALUES (
        p_namespace,
        p_model_id
    )
    ON CONFLICT DO NOTHING;


    -- Serialize quota reservations for this model.
    -- Other workers must wait for this transaction.

    SELECT s.cooldown_until
    INTO v_cooldown

    FROM public.ai_quota_state AS s

    WHERE s.namespace = p_namespace
      AND s.model_id = p_model_id

    FOR UPDATE;


    -- Read the current time after acquiring the lock.

    v_now := clock_timestamp();

    v_window_start :=
        v_now - make_interval(
            secs => p_window_seconds
        );


    -- Google's quota day resets at midnight
    -- America/Los_Angeles, including DST changes.

    v_pacific_date :=
        (v_now AT TIME ZONE
            'America/Los_Angeles')::DATE;

    v_day_start :=
        v_pacific_date::TIMESTAMP
        AT TIME ZONE 'America/Los_Angeles';

    v_next_day :=
        (v_pacific_date + 1)::TIMESTAMP
        AT TIME ZONE 'America/Los_Angeles';


    -- Check shared model cooldown.

    IF v_cooldown IS NOT NULL
       AND v_cooldown > v_now
    THEN

        RETURN QUERY
        SELECT FALSE,
               'cooldown'::TEXT,
               EXTRACT(
                   EPOCH FROM v_cooldown - v_now
               )::DOUBLE PRECISION;

        RETURN;

    END IF;


    -- Check daily request consumption.

    SELECT COUNT(*)
    INTO v_daily_requests

    FROM public.ai_quota_attempts AS a

    WHERE a.namespace = p_namespace
      AND a.model_id = p_model_id
      AND a.admitted_at >= v_day_start
      AND a.admitted_at < v_next_day;


    IF v_daily_requests >= p_rpd THEN

        RETURN QUERY
        SELECT FALSE,
               'daily-quota'::TEXT,
               EXTRACT(
                   EPOCH FROM v_next_day - v_now
               )::DOUBLE PRECISION;

        RETURN;

    END IF;


    -- Check rolling request and input-token budgets.

    SELECT
        COUNT(*),
        COALESCE(SUM(a.input_tokens), 0),
        MIN(a.admitted_at)

    INTO
        v_minute_requests,
        v_minute_tokens,
        v_oldest_attempt

    FROM public.ai_quota_attempts AS a

    WHERE a.namespace = p_namespace
      AND a.model_id = p_model_id
      AND a.admitted_at > v_window_start;


    IF v_minute_requests >= p_rpm THEN

        RETURN QUERY
        SELECT FALSE,
               'rpm'::TEXT,
               GREATEST(
                   0.01,
                   EXTRACT(
                       EPOCH FROM (
                           v_oldest_attempt
                           + make_interval(
                               secs => p_window_seconds
                           )
                           - v_now
                       )
                   )
               )::DOUBLE PRECISION;

        RETURN;

    END IF;


    IF v_minute_tokens + p_input_tokens > p_tpm THEN

        RETURN QUERY
        SELECT FALSE,
               'tpm'::TEXT,
               GREATEST(
                   0.01,
                   EXTRACT(
                       EPOCH FROM (
                           v_oldest_attempt
                           + make_interval(
                               secs => p_window_seconds
                           )
                           - v_now
                       )
                   )
               )::DOUBLE PRECISION;

        RETURN;

    END IF;


    -- All quota checks passed.
    -- Reserve capacity before contacting the model.

    INSERT INTO public.ai_quota_attempts (
        namespace,
        model_id,
        admitted_at,
        input_tokens
    )
    VALUES (
        p_namespace,
        p_model_id,
        v_now,
        p_input_tokens
    );


    RETURN QUERY
    SELECT TRUE,
           'admitted'::TEXT,
           0.0::DOUBLE PRECISION;

END;
$$;


-- Do not expose this function to ordinary public
-- Supabase API users.

REVOKE EXECUTE ON FUNCTION public.reserve_ai_quota(
    TEXT,
    TEXT,
    INTEGER,
    INTEGER,
    INTEGER,
    INTEGER,
    DOUBLE PRECISION
)
FROM PUBLIC, anon, authenticated;
