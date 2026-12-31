-- Browser database roles may not change data.
--
-- anon and authenticated are the roles behind Supabase's public web address.
-- No Lion BI app uses it: web, phone and desktop call the API, which connects
-- as service_role. Row rules already keep companies apart, but inside a company
-- these roles could still change drafts, the activity log and others directly,
-- without the API's permission and approval checks.
--
-- 1. Take every write right on public tables from both roles, and every right
--    from anon. SELECT for authenticated stays, still under row rules.
-- 2. Take SELECT on public.users from authenticated: a coworker's row holds a
--    password hash and a two-step login secret.
-- 3. Stop new tables from getting these rights automatically. A later migration
--    must grant SELECT itself if a browser role needs it.
--
-- service_role is never touched. Safe to run twice.
BEGIN;

DO $lockdown$
DECLARE
  item record;
BEGIN
  FOR item IN
    SELECT c.oid::regclass AS name
      FROM pg_catalog.pg_class c
      JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
  LOOP
    EXECUTE format('REVOKE ALL ON TABLE %s FROM anon', item.name);
    EXECUTE format('REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER ON TABLE %s FROM authenticated', item.name);
  END LOOP;
END
$lockdown$;

REVOKE ALL ON TABLE public.users FROM authenticated;

ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM anon, authenticated;

COMMIT;
