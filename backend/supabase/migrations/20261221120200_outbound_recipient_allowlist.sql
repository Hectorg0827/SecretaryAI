-- Recipient allowlist for the outbound watchdog (app/safety/outbound_watchdog.py).
-- An outbound email/SMS/WhatsApp/file share/portal submit is only delivered to
-- a team member's address or to an entry in this list. Server-written only;
-- members can read their own company's list.

CREATE TABLE IF NOT EXISTS public.outbound_recipient_allowlist (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id  UUID NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    kind        TEXT NOT NULL CHECK (kind IN ('email', 'domain', 'phone')),
    value       TEXT NOT NULL CHECK (char_length(value) BETWEEN 3 AND 254 AND value = lower(value)),
    note        TEXT CHECK (note IS NULL OR char_length(note) <= 200),
    created_by  UUID REFERENCES public.users(id) ON DELETE SET NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (company_id, kind, value)
);

ALTER TABLE public.outbound_recipient_allowlist ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS outbound_allowlist_company_read ON public.outbound_recipient_allowlist;
CREATE POLICY outbound_allowlist_company_read ON public.outbound_recipient_allowlist
    FOR SELECT TO authenticated
    USING (company_id = ((auth.jwt() ->> 'company_id'))::uuid);

REVOKE ALL ON TABLE public.outbound_recipient_allowlist FROM PUBLIC, anon, authenticated;
GRANT SELECT ON TABLE public.outbound_recipient_allowlist TO authenticated;

DO $grants$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'service_role') THEN
        REVOKE ALL ON TABLE public.outbound_recipient_allowlist FROM service_role;
        -- DELETE is needed to remove a recipient; removals are audited in action_log.
        GRANT SELECT, INSERT, DELETE ON TABLE public.outbound_recipient_allowlist TO service_role;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = 'secretary_runtime') THEN
        REVOKE ALL ON TABLE public.outbound_recipient_allowlist FROM secretary_runtime;
        GRANT SELECT, INSERT, DELETE ON TABLE public.outbound_recipient_allowlist TO secretary_runtime;
    END IF;
END
$grants$;
