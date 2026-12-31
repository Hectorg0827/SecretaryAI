-- Company-wide automation kill switch (source of truth; Redis is only a cache).
--
-- One row per company. No row means automation has never been paused.
-- The API (service role) is the only writer; it audits every change in
-- public.action_log. Members of the company may read their own row so the
-- web header can show a "paused" indicator. Nobody may DELETE or TRUNCATE a
-- row from a client or runtime role: resuming is an UPDATE to paused=false,
-- which keeps the latest decision visible.

CREATE TABLE IF NOT EXISTS public.automation_controls (
    company_id            UUID PRIMARY KEY REFERENCES public.companies(id) ON DELETE CASCADE,
    paused                BOOLEAN NOT NULL DEFAULT false,
    reason                TEXT CHECK (reason IS NULL OR char_length(reason) <= 500),
    changed_by            UUID REFERENCES public.users(id) ON DELETE SET NULL,
    changed_by_role       TEXT CHECK (changed_by_role IS NULL OR changed_by_role IN ('owner', 'manager')),
    changed_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
    allow_manager_toggle  BOOLEAN NOT NULL DEFAULT false
);

ALTER TABLE public.automation_controls ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS automation_controls_company_read ON public.automation_controls;
CREATE POLICY automation_controls_company_read ON public.automation_controls
    FOR SELECT TO authenticated
    USING (company_id = ((auth.jwt() ->> 'company_id'))::uuid);

REVOKE ALL ON TABLE public.automation_controls FROM PUBLIC, anon, authenticated;
GRANT SELECT ON TABLE public.automation_controls TO authenticated;

DO $grants$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'service_role') THEN
        REVOKE ALL ON TABLE public.automation_controls FROM service_role;
        GRANT SELECT, INSERT, UPDATE ON TABLE public.automation_controls TO service_role;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'secretary_runtime') THEN
        REVOKE ALL ON TABLE public.automation_controls FROM secretary_runtime;
        GRANT SELECT, INSERT, UPDATE ON TABLE public.automation_controls TO secretary_runtime;
    END IF;
END
$grants$;

COMMENT ON TABLE public.automation_controls IS
    'Kill switch: when paused, all automation for the company stops. Reads stay allowed. '
    'Writers must audit every change in public.action_log.';
