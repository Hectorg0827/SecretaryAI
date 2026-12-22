-- Issue #206 class of problem: deleting a company must never silently erase
-- its append-only logistics history.
--
-- Before this migration, logistics_events.company_id referenced companies
-- with ON DELETE CASCADE. Any principal able to DELETE a companies row
-- (including the BYPASSRLS service_role) therefore erased the whole ledger,
-- even though it had no direct DELETE grant on logistics_events
-- (scripts/test_logistics_parent_cascade_bypass.sql reproduces this).
--
-- After this migration the foreign key is ON DELETE RESTRICT:
--   * A company that has logistics history cannot be hard-deleted by anyone,
--     including the table owner. The DELETE fails with SQLSTATE 23503.
--   * A company with no logistics history can still be deleted as before.
--   * Lawful company erasure stays a separate, deliberate process
--     (app/company_erasure). That independently approved executor must
--     remove the ledger rows explicitly, under its own audited, privileged
--     identity, BEFORE the company row. Ordinary runtime roles still hold no
--     DELETE on logistics_events, so they cannot do this.
--
-- Additive and idempotent. It does not touch rows, grants or the append-only
-- UPDATE trigger. It was not applied to any hosted Supabase project.

DO $restrict_company_fk$
DECLARE
    fk record;
BEGIN
    -- Drop every FK from logistics_events to companies whatever its name,
    -- so a hand-made staging constraint cannot survive with CASCADE.
    FOR fk IN
        SELECT conname
          FROM pg_constraint
         WHERE conrelid = 'public.logistics_events'::regclass
           AND confrelid = 'public.companies'::regclass
           AND contype = 'f'
    LOOP
        EXECUTE format('ALTER TABLE public.logistics_events DROP CONSTRAINT %I', fk.conname);
    END LOOP;
END;
$restrict_company_fk$;

ALTER TABLE public.logistics_events
    ADD CONSTRAINT logistics_events_company_id_fkey
    FOREIGN KEY (company_id) REFERENCES public.companies(id)
    ON DELETE RESTRICT;

COMMENT ON CONSTRAINT logistics_events_company_id_fkey ON public.logistics_events IS
    'RESTRICT (issue #206): a company with logistics history cannot be hard-deleted. '
    'Lawful erasure must remove ledger rows explicitly through the separately approved executor.';
