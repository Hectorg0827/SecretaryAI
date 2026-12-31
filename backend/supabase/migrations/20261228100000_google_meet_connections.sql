-- One person's own permission for Lion BI to read their Google Meet calls.
-- Additive only. RLS on with no policy: the server is the only reader and writer.
-- The key is stored encrypted. No call, transcript or summary is stored here.
CREATE TABLE IF NOT EXISTS public.google_meet_connections (
    company_id    uuid NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    user_id       uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    refresh_token text NOT NULL CHECK (length(refresh_token) BETWEEN 1 AND 8000),
    connected_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (company_id, user_id)
);
ALTER TABLE public.google_meet_connections ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.google_meet_connections FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.google_meet_connections TO service_role;
