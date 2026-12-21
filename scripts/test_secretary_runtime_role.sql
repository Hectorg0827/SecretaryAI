-- Disposable PostgreSQL check of backend/supabase/migrations/20261203030547_secretary_runtime_role.sql.
-- Read-only catalog assertions; mirrors backend/app/auth/runtime_role_audit.py.
-- Run only on a disposable local database right after the migration.
DO $runtime_shape$
DECLARE
  runtime pg_catalog.pg_roles%ROWTYPE;
  extra_grants integer;
BEGIN
  SELECT * INTO runtime FROM pg_catalog.pg_roles WHERE rolname = 'secretary_runtime';
  IF NOT FOUND THEN
    RAISE EXCEPTION 'secretary_runtime was not created';
  END IF;
  IF runtime.rolcanlogin THEN
    RAISE EXCEPTION 'The migration must not enable LOGIN; the operator does that out of band';
  END IF;
  IF runtime.rolsuper OR runtime.rolbypassrls OR runtime.rolcreaterole
     OR runtime.rolcreatedb OR runtime.rolreplication OR runtime.rolinherit THEN
    RAISE EXCEPTION 'secretary_runtime has an elevated attribute';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members m WHERE m.member = runtime.oid) THEN
    RAISE EXCEPTION 'secretary_runtime is a member of another role';
  END IF;
  IF EXISTS (
    SELECT 1 FROM pg_catalog.pg_class c
     JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'public' AND c.relowner = runtime.oid
  ) THEN
    RAISE EXCEPTION 'secretary_runtime owns a public table';
  END IF;

  -- The startup audit's exact rules.
  IF pg_catalog.has_table_privilege('secretary_runtime', 'public.companies', 'DELETE, TRUNCATE') THEN
    RAISE EXCEPTION 'secretary_runtime can delete or truncate companies';
  END IF;
  IF pg_catalog.has_table_privilege('secretary_runtime', 'public.logistics_events', 'DELETE, UPDATE, TRUNCATE') THEN
    RAISE EXCEPTION 'secretary_runtime can delete, update or truncate logistics_events';
  END IF;
  IF NOT pg_catalog.has_table_privilege('secretary_runtime', 'public.logistics_events', 'SELECT')
     OR NOT pg_catalog.has_table_privilege('secretary_runtime', 'public.logistics_events', 'INSERT') THEN
    RAISE EXCEPTION 'secretary_runtime is missing the ledger read/append grants the startup audit requires';
  END IF;

  -- Nothing else granted directly to the role on any public table or view.
  SELECT count(*) INTO extra_grants
    FROM pg_catalog.pg_class c
    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
    CROSS JOIN LATERAL pg_catalog.aclexplode(c.relacl) AS acl
   WHERE n.nspname = 'public'
     AND acl.grantee = runtime.oid
     AND NOT (c.oid = 'public.logistics_events'::regclass AND acl.privilege_type IN ('SELECT', 'INSERT'));
  IF extra_grants <> 0 THEN
    RAISE EXCEPTION 'secretary_runtime has % unexpected table grants', extra_grants;
  END IF;

  -- The ledger keeps row-level security with no policy for this role, so the
  -- read/append grants let it see and add no rows.
  IF NOT (SELECT c.relrowsecurity FROM pg_catalog.pg_class c WHERE c.oid = 'public.logistics_events'::regclass) THEN
    RAISE EXCEPTION 'logistics_events must keep row-level security enabled';
  END IF;
  IF EXISTS (
    SELECT 1 FROM pg_catalog.pg_policies p
     WHERE p.schemaname = 'public' AND p.tablename = 'logistics_events'
       AND ('secretary_runtime' = ANY (p.roles) OR 'public' = ANY (p.roles))
  ) THEN
    RAISE EXCEPTION 'A logistics_events policy applies to secretary_runtime';
  END IF;
  RAISE NOTICE 'PASS: secretary_runtime is NOLOGIN, unprivileged, and holds only ledger read/append';
END
$runtime_shape$;
