-- Staging pilot, additive. Custom JWTs are authenticated by FastAPI.
-- No direct PostgREST access for browser roles. Every service query is owner-scoped.
BEGIN;
CREATE UNIQUE INDEX IF NOT EXISTS lola_watch_owner_identity ON public.users(company_id,id);

CREATE TABLE public.lola_watches (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL,
    user_id uuid NOT NULL,
    slot smallint NOT NULL CHECK (slot BETWEEN 1 AND 12),
    revision integer NOT NULL DEFAULT 1 CHECK (revision >= 1),
    plan jsonb NOT NULL CHECK (jsonb_typeof(plan) = 'object' AND octet_length(plan::text) < 8192),
    data jsonb NOT NULL CHECK (jsonb_typeof(data) = 'object' AND octet_length(data::text) <= 1048576),
    paused boolean NOT NULL DEFAULT false,
    due_at timestamptz NOT NULL DEFAULT now(),
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (company_id,user_id) REFERENCES public.users(company_id,id) ON DELETE CASCADE,
    UNIQUE (company_id,user_id,slot)
);
CREATE INDEX lola_watches_due ON public.lola_watches(due_at,id) WHERE NOT paused;
ALTER TABLE public.lola_watches ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.lola_watches FORCE ROW LEVEL SECURITY;
REVOKE ALL PRIVILEGES ON TABLE public.lola_watches FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT, INSERT, DELETE ON TABLE public.lola_watches TO service_role;
GRANT UPDATE (revision, plan, data, paused, due_at) ON public.lola_watches TO service_role;
COMMIT;
