-- Report Studio: which reports the owner lets each person open, and the reports
-- people save for themselves. Owners need no row; everyone else starts with
-- none. Server-only. Additive only; safe to run twice.
BEGIN;

CREATE TABLE IF NOT EXISTS public.report_access (
    company_id  uuid        NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    user_id     uuid        NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    report      text        NOT NULL CHECK (report IN
                  ('sales','receivables','payables','profit','stock','stock_movement','stock_value')),
    -- The job the person had when the owner said yes. A new job needs a new yes.
    role        text        NOT NULL CHECK (length(role) BETWEEN 1 AND 40 AND role <> 'owner'),
    granted_by  uuid        REFERENCES public.users(id) ON DELETE SET NULL,
    granted_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (company_id, user_id, report),
    CONSTRAINT report_access_rep_reports
        CHECK (role <> 'sales_rep' OR report IN ('sales','receivables','stock'))
);

CREATE TABLE IF NOT EXISTS public.saved_reports (
    id          uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id  uuid        NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    user_id     uuid        NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    name        text        NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 100),
    definition  jsonb       NOT NULL CHECK (jsonb_typeof(definition) = 'object' AND length(definition::text) <= 4000),
    updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_saved_reports_person ON public.saved_reports (company_id, user_id, updated_at DESC);

-- Going back to an earlier job must not bring its reports back: any change of
-- job marks the choices as used up. The rows stay so the owner is told.
CREATE OR REPLACE FUNCTION public.report_access_job_changed() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = '' AS $fn$
BEGIN
    UPDATE public.report_access SET role = 'earlier job' WHERE user_id = NEW.id;
    RETURN NULL;
END
$fn$;
REVOKE ALL ON FUNCTION public.report_access_job_changed() FROM PUBLIC, anon, authenticated, service_role;
DROP TRIGGER IF EXISTS report_access_job_changed ON public.users;
CREATE TRIGGER report_access_job_changed AFTER UPDATE OF role ON public.users
    FOR EACH ROW WHEN (OLD.role IS DISTINCT FROM NEW.role)
    EXECUTE FUNCTION public.report_access_job_changed();

DO $access$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['report_access','saved_reports'] LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('REVOKE ALL ON public.%I FROM PUBLIC, anon, authenticated, service_role', t);
        EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON public.%I TO service_role', t);
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'secretary_runtime') THEN
            EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON public.%I TO secretary_runtime', t);
        END IF;
    END LOOP;
END
$access$;
COMMIT;
