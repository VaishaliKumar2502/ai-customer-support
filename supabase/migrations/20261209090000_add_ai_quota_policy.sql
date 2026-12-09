-- One policy per shared provider quota namespace. Change only with workers stopped.
CREATE TABLE public.ai_quota_policy (
    namespace TEXT PRIMARY KEY,
    requests_per_minute INTEGER NOT NULL CHECK (requests_per_minute > 0),
    tokens_per_minute INTEGER NOT NULL CHECK (tokens_per_minute > 0),
    requests_per_day INTEGER NOT NULL CHECK (requests_per_day > 0),
    window_seconds DOUBLE PRECISION NOT NULL CHECK (window_seconds > 0),
    retention_days INTEGER NOT NULL CHECK (retention_days >= 3)
);

ALTER TABLE public.ai_quota_policy ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.ai_quota_policy FROM PUBLIC, anon, authenticated;
