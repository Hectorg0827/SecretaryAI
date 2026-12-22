-- Disposable PostgreSQL ONLY. Never run against staging or production.
-- Issue #206 regression: after 20261221070000 a company with logistics history
-- cannot be hard-deleted by the service role OR the table owner, while a
-- company without history can still be deleted. Everything runs inside one
-- transaction and is rolled back, so later CI steps that still describe the
-- pre-fix CASCADE shape keep their own preconditions.
\set ON_ERROR_STOP on
BEGIN;

\i backend/supabase/migrations/20261221070000_logistics_company_delete_restrict.sql
-- Idempotent: a second application must succeed and leave one FK.
\i backend/supabase/migrations/20261221070000_logistics_company_delete_restrict.sql

-- Reproduce the observed staging parent grant inside the rollback only.
GRANT SELECT, DELETE ON TABLE public.companies TO service_role;

DO $shape$
BEGIN
  IF (SELECT count(*) FROM pg_constraint
       WHERE conrelid='public.logistics_events'::regclass
         AND confrelid='public.companies'::regclass AND contype='f') <> 1 THEN
    RAISE EXCEPTION 'Expected exactly one company FK on logistics_events';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
       WHERE conrelid='public.logistics_events'::regclass
         AND confrelid='public.companies'::regclass AND confdeltype='r') THEN
    RAISE EXCEPTION 'Company FK is not ON DELETE RESTRICT';
  END IF;
  -- Append-only guarantees are unchanged.
  IF has_table_privilege('service_role','public.logistics_events','DELETE')
     OR has_table_privilege('service_role','public.logistics_events','UPDATE')
     OR has_table_privilege('service_role','public.logistics_events','TRUNCATE') THEN
    RAISE EXCEPTION 'service_role regained destructive ledger privileges';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_trigger
       WHERE tgrelid='public.logistics_events'::regclass
         AND tgname='trg_logistics_events_append_only' AND NOT tgisinternal) THEN
    RAISE EXCEPTION 'UPDATE guard trigger lost';
  END IF;
END;
$shape$;

INSERT INTO public.companies (id, name) VALUES
  ('11111111-1111-4111-8111-111111112061', 'ci-206-with-history'),
  ('11111111-1111-4111-8111-111111112062', 'ci-206-without-history');
INSERT INTO public.logistics_events
  (event_id, company_id, shipment_id, kind, source, recorded_at, idempotency_key)
VALUES ('ci-206-event', '11111111-1111-4111-8111-111111112061', 'ci-206-shipment',
        'milestone', 'system_calculated', '2026-12-21T00:00:00Z', 'ci-206-key');

-- 1. The BYPASSRLS service role can no longer erase history via the parent.
SET LOCAL ROLE service_role;
DO $service$
BEGIN
  BEGIN
    DELETE FROM public.companies WHERE id='11111111-1111-4111-8111-111111112061';
    RAISE EXCEPTION 'service_role deleted a company with logistics history';
  EXCEPTION WHEN foreign_key_violation THEN NULL;
  END;
END;
$service$;
RESET ROLE;

-- 2. Even the table owner is blocked: erasure must be explicit, not a cascade.
DO $owner$
BEGIN
  BEGIN
    DELETE FROM public.companies WHERE id='11111111-1111-4111-8111-111111112061';
    RAISE EXCEPTION 'owner cascade erased logistics history';
  EXCEPTION WHEN foreign_key_violation THEN NULL;
  END;
  IF NOT EXISTS (SELECT 1 FROM public.logistics_events WHERE event_id='ci-206-event')
     OR NOT EXISTS (SELECT 1 FROM public.companies
                     WHERE id='11111111-1111-4111-8111-111111112061') THEN
    RAISE EXCEPTION 'Company or ledger row was lost';
  END IF;
END;
$owner$;

-- 3. A company with no logistics history can still be deleted.
DELETE FROM public.companies WHERE id='11111111-1111-4111-8111-111111112062';
DO $nohistory$
BEGIN
  IF EXISTS (SELECT 1 FROM public.companies
              WHERE id='11111111-1111-4111-8111-111111112062') THEN
    RAISE EXCEPTION 'Company without history could not be deleted';
  END IF;
END;
$nohistory$;

-- 4. A deliberate, privileged erasure path still works: explicit ledger
--    removal first (owner only; ordinary roles hold no DELETE), then company.
DELETE FROM public.logistics_events WHERE company_id='11111111-1111-4111-8111-111111112061';
DELETE FROM public.companies WHERE id='11111111-1111-4111-8111-111111112061';

ROLLBACK;
SELECT 'PASS logistics_company_delete_restrict (issue #206)' AS result;
