-- Disposable PostgreSQL check of 20261231200000_browser_roles_read_only.sql.
DO $check$
DECLARE
  bad text;
BEGIN
  SELECT string_agg(r.role || ' on ' || c.oid::regclass::text, ', ') INTO bad
    FROM pg_catalog.pg_class c
    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
    CROSS JOIN (VALUES ('anon'), ('authenticated')) AS r(role)
   WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
     AND (pg_catalog.has_table_privilege(r.role, c.oid, 'INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER')
          OR pg_catalog.has_any_column_privilege(r.role, c.oid, 'INSERT, UPDATE, REFERENCES'));
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'Browser roles can still change: %', bad;
  END IF;

  SELECT string_agg(c.oid::regclass::text, ', ') INTO bad
    FROM pg_catalog.pg_class c
    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
   WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p', 'v', 'm', 'f')
     AND pg_catalog.has_any_column_privilege('anon', c.oid, 'SELECT');
  IF bad IS NOT NULL THEN
    RAISE EXCEPTION 'anon can still read: %', bad;
  END IF;

  IF NOT pg_catalog.has_table_privilege('service_role', 'public.drafts', 'SELECT')
     OR NOT pg_catalog.has_table_privilege('service_role', 'public.drafts', 'INSERT')
     OR NOT pg_catalog.has_table_privilege('service_role', 'public.drafts', 'UPDATE') THEN
    RAISE EXCEPTION 'The API role lost its access';
  END IF;
  IF NOT pg_catalog.has_table_privilege('authenticated', 'public.drafts', 'SELECT') THEN
    RAISE EXCEPTION 'Reading must stay as it was';
  END IF;
  IF pg_catalog.has_any_column_privilege('authenticated', 'public.users', 'SELECT') THEN
    RAISE EXCEPTION 'authenticated can read password hashes';
  END IF;
  IF NOT pg_catalog.has_table_privilege('service_role', 'public.users', 'SELECT') THEN
    RAISE EXCEPTION 'The API role cannot read users';
  END IF;
END
$check$;

-- A table made later gets nothing for the browser roles; the API role still does.
BEGIN;
CREATE TABLE public.zz_browser_default_check (id integer);
DO $check$
BEGIN
  IF pg_catalog.has_table_privilege('anon', 'public.zz_browser_default_check', 'SELECT, INSERT, UPDATE, DELETE')
     OR pg_catalog.has_table_privilege('authenticated', 'public.zz_browser_default_check', 'SELECT, INSERT, UPDATE, DELETE') THEN
    RAISE EXCEPTION 'New tables still open to the browser roles';
  END IF;
  IF NOT pg_catalog.has_table_privilege('service_role', 'public.zz_browser_default_check', 'INSERT') THEN
    RAISE EXCEPTION 'New tables must stay open to the API role';
  END IF;
END
$check$;
ROLLBACK;

-- The real thing: a signed-in browser role is refused.
BEGIN;
SET LOCAL ROLE authenticated;
DO $check$
BEGIN
  BEGIN
    UPDATE public.drafts SET company_id = company_id;
  EXCEPTION WHEN insufficient_privilege THEN
    RETURN;
  END;
  RAISE EXCEPTION 'A browser role changed drafts';
END
$check$;
ROLLBACK;
