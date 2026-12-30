-- Field sales: who reports to whom, license links, product details, and store visits.
-- Server only. Account ids belong to the company's own accounting source.
-- Additive only: no existing table changes. Safe to run twice.
BEGIN;

CREATE TABLE IF NOT EXISTS public.field_settings (
    company_id uuid  NOT NULL REFERENCES public.companies(id),
    kind       text  NOT NULL CHECK (kind IN ('team','license','product')),
    ref        text  NOT NULL CHECK (length(ref) BETWEEN 1 AND 150),
    data       jsonb NOT NULL,
    PRIMARY KEY (company_id, kind, ref)
);

CREATE TABLE IF NOT EXISTS public.field_visits (
    company_id uuid        NOT NULL REFERENCES public.companies(id),
    id         uuid        NOT NULL,
    account    text        NOT NULL CHECK (length(account) BETWEEN 1 AND 150),
    author     uuid        NOT NULL REFERENCES public.users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    data       jsonb       NOT NULL,
    PRIMARY KEY (company_id, id)
);

CREATE INDEX IF NOT EXISTS idx_field_visits_history
    ON public.field_visits (company_id, account, created_at DESC);

ALTER TABLE public.field_settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.field_visits ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS company_isolation ON public.field_settings;
CREATE POLICY company_isolation ON public.field_settings FOR ALL TO authenticated
    USING (company_id = (auth.jwt() ->> 'company_id')::uuid)
    WITH CHECK (company_id = (auth.jwt() ->> 'company_id')::uuid);
DROP POLICY IF EXISTS company_isolation ON public.field_visits;
CREATE POLICY company_isolation ON public.field_visits FOR ALL TO authenticated
    USING (company_id = (auth.jwt() ->> 'company_id')::uuid)
    WITH CHECK (company_id = (auth.jwt() ->> 'company_id')::uuid);
REVOKE ALL ON public.field_settings, public.field_visits FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT, INSERT, UPDATE ON public.field_settings TO service_role;
-- A saved visit is a record of what happened: it can be added and read, never changed.
GRANT SELECT, INSERT ON public.field_visits TO service_role;
COMMIT;
