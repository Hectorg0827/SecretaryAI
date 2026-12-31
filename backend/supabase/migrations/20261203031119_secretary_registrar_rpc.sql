-- Private sign-up procedure and its restricted login
-- (docs/DEPLOY_CHECKLIST.md Step A3, prerequisite 2).
--
-- Promotes the reviewed proposal
-- docs/compliance/sql-proposals/registrar_rpc_REVIEW_ONLY.sql (see
-- docs/compliance/DEDICATED_REGISTRAR_PRIVILEGE_GATE_20261116.md) to a versioned
-- migration. The function and its EXECUTE grants are byte-identical to the
-- proposal; scripts/check_registrar_migration_parity.py keeps them identical.
-- One difference: an existing secretary_registrar role with an elevated
-- attribute, a role membership or a public table it owns stops this migration
-- instead of being adopted.
--
-- Lives in backend/supabase/migrations, next to the production schema it needs:
-- public.company_features and public.policy_rules come from
-- 20250328000007_phase1_schema.sql. The staging chain in supabase/migrations has
-- neither table.
--
-- secretary_registrar stays NOLOGIN with no password; the operator enables LOGIN
-- with a fresh password out of band. The role gets no table privileges and can
-- only EXECUTE the private RPC. No role or function here can DELETE a company.
-- All changes commit together, so the function is never executable by PUBLIC.
BEGIN;

DO $registrar_role$
DECLARE
  existing pg_catalog.pg_roles%ROWTYPE;
BEGIN
  SELECT * INTO existing FROM pg_catalog.pg_roles WHERE rolname = 'secretary_registrar';
  IF NOT FOUND THEN
    CREATE ROLE secretary_registrar NOLOGIN NOINHERIT NOSUPERUSER NOBYPASSRLS
      NOCREATEROLE NOCREATEDB NOREPLICATION;
  ELSIF existing.rolsuper OR existing.rolbypassrls OR existing.rolcreaterole
        OR existing.rolcreatedb OR existing.rolreplication OR existing.rolinherit THEN
    -- Changing these attributes needs a superuser, which hosted Supabase
    -- migrations are not. Fail closed instead of adopting an unsafe login.
    RAISE EXCEPTION 'secretary_registrar already exists with elevated attributes; fix the role by hand first';
  END IF;
  IF EXISTS (
    SELECT 1 FROM pg_catalog.pg_auth_members m
     WHERE m.member = (SELECT oid FROM pg_catalog.pg_roles WHERE rolname = 'secretary_registrar')
  ) THEN
    RAISE EXCEPTION 'secretary_registrar must not be a member of any other role';
  END IF;
  IF EXISTS (
    SELECT 1 FROM pg_catalog.pg_class c
     JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
     WHERE n.nspname = 'public'
       AND c.relowner = (SELECT oid FROM pg_catalog.pg_roles WHERE rolname = 'secretary_registrar')
  ) THEN
    RAISE EXCEPTION 'secretary_registrar must not own any public table';
  END IF;
END
$registrar_role$;

-- No tenant table access: the registrar can only EXECUTE the private RPC.
GRANT USAGE ON SCHEMA secretary_internal TO secretary_registrar;
REVOKE ALL PRIVILEGES ON TABLE
  public.companies, public.users, public.company_features, public.policy_rules
  FROM secretary_registrar;

CREATE OR REPLACE FUNCTION secretary_internal.register_owner_atomic(
  p_company_name text,
  p_email text,
  p_hashed_password text,
  p_full_name text
)
RETURNS TABLE(company_id uuid, user_id uuid)
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, pg_temp
AS $register$
DECLARE
  v_company uuid;
  v_user uuid;
BEGIN
  -- The API owns password and email syntax validation; this function enforces
  -- a minimal independently verified boundary, and never accepts a caller-
  -- supplied tenant UUID or role.
  IF session_user <> 'secretary_registrar' THEN
    RAISE EXCEPTION 'Registration role unavailable'
      USING ERRCODE = '42501';
  END IF;
  IF p_company_name IS NULL OR length(btrim(p_company_name)) = 0
     OR length(p_company_name) > 250
     OR p_email IS NULL OR length(p_email) > 320
     OR p_email !~ '^[^@[:space:]]+@[^@[:space:]]+[.][^@[:space:]]+$'
     OR p_hashed_password IS NULL OR length(p_hashed_password) < 30
  THEN
    RAISE EXCEPTION 'Invalid registration fields'
      USING ERRCODE = '22023';
  END IF;

  -- One function invocation = one PG statement transaction. Any failed
  -- feature, policy or user INSERT unwinds the whole function call.
  INSERT INTO public.companies(name) VALUES (p_company_name)
    RETURNING id INTO v_company;

  INSERT INTO public.company_features
    (company_id, computer_use_enabled, browser_auto_enabled,
     require_approval_above, file_ingestion_enabled)
  VALUES (v_company, FALSE, TRUE, 500.00, TRUE);

  -- Mirror app.domain.policy._default_rules, enforced by a parity CI test.
  INSERT INTO public.policy_rules
    (company_id, rule_name, description, action_class, effect,
     priority, paths_match, approval_roles, approval_count)
  VALUES
    (v_company, 'allow_all_reads',
     'Read-only data access is always allowed.',
     'read', 'allow', 10, NULL, ARRAY['owner','manager']::text[], 1),
    (v_company, 'allow_drafts',
     'Drafts (pending approval) can be created without pre-approval.',
     'draft', 'allow', 20, NULL, ARRAY['owner','manager']::text[], 1),
    (v_company, 'require_approval_commits',
     'Any committed action requires manager or owner approval.',
     'commit', 'require_approval', 50, NULL, ARRAY['owner','manager']::text[], 1),
    (v_company, 'deny_destructive',
     'Destructive actions are denied unless overridden.',
     'destructive', 'deny', 60, NULL, ARRAY['owner','manager']::text[], 1),
    (v_company, 'deny_computer_use_commits',
     'Commit actions executed via computer-use are denied; only API and browser paths may commit.',
     'commit', 'deny', 40, ARRAY['computer_use']::text[], ARRAY['owner','manager']::text[], 1);

  INSERT INTO public.users(
    company_id, email, hashed_password, full_name, role, is_active
  ) VALUES (
    v_company, p_email, p_hashed_password, nullif(p_full_name,''), 'owner', TRUE
  ) RETURNING id INTO v_user;

  RETURN QUERY SELECT v_company, v_user;
END
$register$;

-- Postgres defaults new functions to EXECUTE for PUBLIC; explicitly remove it.
REVOKE ALL ON FUNCTION secretary_internal.register_owner_atomic(text,text,text,text)
  FROM PUBLIC, anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION secretary_internal.register_owner_atomic(text,text,text,text)
  TO secretary_registrar;

COMMIT;
