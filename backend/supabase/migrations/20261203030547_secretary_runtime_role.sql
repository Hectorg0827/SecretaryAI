-- Restricted runtime database login used by DATABASE_URL
-- (docs/DEPLOY_CHECKLIST.md Step A3, prerequisite 1).
--
-- Lives in backend/supabase/migrations, next to the production schema it needs:
-- public.logistics_events comes from 20261109000011_logistics_journey.sql in the
-- 56-file production set. The staging chain in supabase/migrations has no ledger.
-- One transaction, so a failure leaves no half-configured role behind.
--
-- Deliberately NOLOGIN, with no password. As for secretary_executor and
-- secretary_registrar, the operator turns on LOGIN with a fresh password out of
-- band. The API's startup audit (backend/app/auth/runtime_role_audit.py) then
-- refuses to start unless this role has exactly the shape below.
--
-- With the restricted registrar enabled, the API uses DATABASE_URL only for that
-- audit. So the role gets only what the audit requires: read and append on the
-- logistics ledger. The ledger has row-level security and no policy for this
-- role, so in practice it can see and add no rows.
--
-- Run this once, before the 20261221120000-20261221120400 migrations (kill
-- switch, recipient allowlist, automation recipes). Each of those grants this
-- role its own table access, but only if the role already exists when it runs.
-- Version order does this. The REVOKE below resets every table grant this role
-- holds, so running this file again after them removes those grants; re-apply
-- those migrations afterwards if that happens.
BEGIN;

DO $runtime_role$
DECLARE
  existing pg_catalog.pg_roles%ROWTYPE;
BEGIN
  SELECT * INTO existing FROM pg_catalog.pg_roles WHERE rolname = 'secretary_runtime';
  IF NOT FOUND THEN
    CREATE ROLE secretary_runtime NOLOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS
      NOCREATEROLE NOCREATEDB NOREPLICATION;
  ELSIF existing.rolsuper OR existing.rolbypassrls OR existing.rolcreaterole
        OR existing.rolcreatedb OR existing.rolreplication OR existing.rolinherit THEN
    -- Changing these attributes needs a superuser, which hosted Supabase
    -- migrations are not. Fail closed instead of leaving an unsafe login.
    RAISE EXCEPTION 'secretary_runtime already exists with elevated attributes; fix the role by hand first';
  END IF;
  IF EXISTS (
    SELECT 1 FROM pg_catalog.pg_auth_members m
     WHERE m.member = (SELECT oid FROM pg_catalog.pg_roles WHERE rolname = 'secretary_runtime')
  ) THEN
    RAISE EXCEPTION 'secretary_runtime must not be a member of any other role';
  END IF;
  IF EXISTS (
    SELECT 1 FROM pg_catalog.pg_class c
     JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'public'
       AND c.relowner = (SELECT oid FROM pg_catalog.pg_roles WHERE rolname = 'secretary_runtime')
  ) THEN
    RAISE EXCEPTION 'secretary_runtime must not own any public table';
  END IF;
END
$runtime_role$;

REVOKE ALL ON ALL TABLES IN SCHEMA public FROM secretary_runtime;
GRANT USAGE ON SCHEMA public TO secretary_runtime;
GRANT SELECT, INSERT ON TABLE public.logistics_events TO secretary_runtime;

COMMIT;
