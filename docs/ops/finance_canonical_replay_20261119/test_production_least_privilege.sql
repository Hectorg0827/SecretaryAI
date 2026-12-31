-- Disposable local proof for: hosted_post_replay_least_privilege.py --mode production
-- Run ONLY against a disposable local database AFTER the generated production SQL
-- has been applied. Every fixture row and probe below is rolled back.
-- Never run this against a hosted or shared database.

-- Test 1: the client API roles (anon, authenticated) are refused on real queries.
BEGIN;
SET LOCAL ROLE anon;
DO $anon_denied$
BEGIN
  BEGIN
    PERFORM 1 FROM public.accounts LIMIT 1;
    RAISE EXCEPTION 'anon can read public.accounts';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
  BEGIN
    PERFORM 1 FROM public.companies LIMIT 1;
    RAISE EXCEPTION 'anon can read public.companies';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
END $anon_denied$;
RESET ROLE;
SET LOCAL ROLE authenticated;
SELECT pg_catalog.set_config('request.jwt.claims',
  '{"sub":"10000000-0000-4000-8000-0000000000a1","company_id":"11111111-1111-4111-8111-1111111111a1","role":"authenticated"}', true);
DO $authenticated_denied$
BEGIN
  BEGIN
    PERFORM 1 FROM public.conversations LIMIT 1;
    RAISE EXCEPTION 'authenticated can read public.conversations';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
  BEGIN
    PERFORM 1 FROM public.users LIMIT 1;
    RAISE EXCEPTION 'authenticated can read public.users';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
  BEGIN
    INSERT INTO public.accounts(company_id, name)
    VALUES ('11111111-1111-4111-8111-1111111111a1', '__prod_probe');
    RAISE EXCEPTION 'authenticated can insert into public.accounts';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
  BEGIN
    TRUNCATE public.accounts;
    RAISE EXCEPTION 'authenticated can truncate public.accounts';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
  BEGIN
    PERFORM secretary_internal.custom_access_token_hook('{"claims":{}}'::jsonb);
    RAISE EXCEPTION 'authenticated can execute custom_access_token_hook';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
END $authenticated_denied$;
RESET ROLE;
ROLLBACK;

-- Test 2: the backend's service_role keeps the access it uses, and cannot delete
-- tenants, users or ledger rows.
BEGIN;
INSERT INTO public.companies(id, name)
VALUES ('11111111-1111-4111-8111-1111111111a1', '__prod_tenant_A');
INSERT INTO public.users(id, company_id, email, hashed_password, role)
VALUES ('10000000-0000-4000-8000-0000000000a1', '11111111-1111-4111-8111-1111111111a1',
        'prod-a1@example.invalid', 'invalid-hash', 'owner');
INSERT INTO public.conversations(id, company_id, user_id, title)
VALUES ('20000000-0000-4000-8000-0000000000a1', '11111111-1111-4111-8111-1111111111a1',
        '10000000-0000-4000-8000-0000000000a1', '__prod_conversation');
INSERT INTO public.device_push_tokens(company_id, user_id, token, platform)
VALUES ('11111111-1111-4111-8111-1111111111a1', '10000000-0000-4000-8000-0000000000a1',
        '__prod_probe_token', 'web');
SET LOCAL ROLE service_role;
DO $service_role$
DECLARE
  changed integer;
BEGIN
  UPDATE public.companies SET name = '__prod_tenant_A_renamed'
   WHERE id = '11111111-1111-4111-8111-1111111111a1';
  GET DIAGNOSTICS changed = ROW_COUNT;
  IF changed <> 1 THEN RAISE EXCEPTION 'service_role could not update its company row'; END IF;
  UPDATE public.users SET full_name = '__prod_owner'
   WHERE id = '10000000-0000-4000-8000-0000000000a1';
  GET DIAGNOSTICS changed = ROW_COUNT;
  IF changed <> 1 THEN RAISE EXCEPTION 'service_role could not update its user row'; END IF;
  DELETE FROM public.conversations WHERE id = '20000000-0000-4000-8000-0000000000a1';
  GET DIAGNOSTICS changed = ROW_COUNT;
  IF changed <> 1 THEN RAISE EXCEPTION 'service_role could not delete a conversation'; END IF;
  DELETE FROM public.device_push_tokens WHERE token = '__prod_probe_token';
  GET DIAGNOSTICS changed = ROW_COUNT;
  IF changed <> 1 THEN RAISE EXCEPTION 'service_role could not delete a push token'; END IF;
  BEGIN
    DELETE FROM public.companies WHERE id = '11111111-1111-4111-8111-1111111111a1';
    RAISE EXCEPTION 'service_role deleted a company';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
  BEGIN
    DELETE FROM public.users WHERE id = '10000000-0000-4000-8000-0000000000a1';
    RAISE EXCEPTION 'service_role deleted a user';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
  BEGIN
    DELETE FROM public.logistics_events WHERE false;
    RAISE EXCEPTION 'service_role can delete logistics_events';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
  -- Without CASCADE, PostgreSQL checks the TRUNCATE privilege on the named table
  -- first; a foreign-key refusal (feature_not_supported) means the privilege is held.
  BEGIN
    TRUNCATE public.companies;
    RAISE EXCEPTION 'service_role can truncate companies';
  EXCEPTION
    WHEN insufficient_privilege THEN NULL;
    WHEN feature_not_supported THEN
      RAISE EXCEPTION 'service_role holds TRUNCATE on companies (only foreign keys stopped it)';
  END;
  BEGIN
    TRUNCATE public.users;
    RAISE EXCEPTION 'service_role can truncate users';
  EXCEPTION
    WHEN insufficient_privilege THEN NULL;
    WHEN feature_not_supported THEN
      RAISE EXCEPTION 'service_role holds TRUNCATE on users (only foreign keys stopped it)';
  END;
  BEGIN
    TRUNCATE public.conversations;
    RAISE EXCEPTION 'service_role can truncate conversations';
  EXCEPTION
    WHEN insufficient_privilege THEN NULL;
    WHEN feature_not_supported THEN
      RAISE EXCEPTION 'service_role holds TRUNCATE on conversations (only foreign keys stopped it)';
  END;
END $service_role$;
RESET ROLE;
ROLLBACK;

-- Test 3: the Auth hook adds company_id only from admin-controlled app_metadata,
-- for an existing company and an active user of that company.
BEGIN;
INSERT INTO public.companies(id, name) VALUES
  ('11111111-1111-4111-8111-1111111111a1', '__prod_tenant_A'),
  ('22222222-2222-4222-8222-2222222222b2', '__prod_tenant_B');
INSERT INTO public.users(id, company_id, email, hashed_password, role, is_active) VALUES
  ('10000000-0000-4000-8000-0000000000a1', '11111111-1111-4111-8111-1111111111a1',
   'prod-a1@example.invalid', 'invalid-hash', 'owner', true),
  ('10000000-0000-4000-8000-0000000000a2', '11111111-1111-4111-8111-1111111111a1',
   'prod-a2@example.invalid', 'invalid-hash', 'viewer', false);
DO $auth_hook$
DECLARE
  hook_result jsonb;
BEGIN
  hook_result := secretary_internal.custom_access_token_hook(
    '{"user_id":"10000000-0000-4000-8000-0000000000a1","claims":{"sub":"10000000-0000-4000-8000-0000000000a1","app_metadata":{"company_id":"11111111-1111-4111-8111-1111111111a1"}}}'::jsonb);
  IF hook_result #>> '{claims,company_id}' IS DISTINCT FROM '11111111-1111-4111-8111-1111111111a1' THEN
    RAISE EXCEPTION 'Auth hook did not add company_id for an active owner: %', hook_result;
  END IF;

  hook_result := secretary_internal.custom_access_token_hook(
    '{"user_id":"10000000-0000-4000-8000-0000000000a1","claims":{"sub":"10000000-0000-4000-8000-0000000000a1","company_id":"22222222-2222-4222-8222-2222222222b2","user_metadata":{"company_id":"22222222-2222-4222-8222-2222222222b2"}}}'::jsonb);
  IF hook_result #>> '{claims,company_id}' IS NOT NULL THEN
    RAISE EXCEPTION 'Auth hook trusted a client-supplied company_id: %', hook_result;
  END IF;

  hook_result := secretary_internal.custom_access_token_hook(
    '{"user_id":"10000000-0000-4000-8000-0000000000a1","claims":{"sub":"10000000-0000-4000-8000-0000000000a1","app_metadata":{"company_id":"22222222-2222-4222-8222-2222222222b2"}}}'::jsonb);
  IF hook_result #>> '{claims,company_id}' IS NOT NULL THEN
    RAISE EXCEPTION 'Auth hook bound a user to another tenant: %', hook_result;
  END IF;

  hook_result := secretary_internal.custom_access_token_hook(
    '{"user_id":"10000000-0000-4000-8000-0000000000a2","claims":{"sub":"10000000-0000-4000-8000-0000000000a2","app_metadata":{"company_id":"11111111-1111-4111-8111-1111111111a1"}}}'::jsonb);
  IF hook_result #>> '{claims,company_id}' IS NOT NULL THEN
    RAISE EXCEPTION 'Auth hook added company_id for an inactive user: %', hook_result;
  END IF;

  hook_result := secretary_internal.custom_access_token_hook(
    '{"user_id":"10000000-0000-4000-8000-0000000000a1","claims":{"sub":"10000000-0000-4000-8000-0000000000a1","app_metadata":{"company_id":"33333333-3333-4333-8333-3333333333c3"}}}'::jsonb);
  IF hook_result #>> '{claims,company_id}' IS NOT NULL THEN
    RAISE EXCEPTION 'Auth hook added company_id for a company that does not exist: %', hook_result;
  END IF;

  -- Existing tenant metadata alone must never establish membership.
  hook_result := secretary_internal.custom_access_token_hook(
    '{"claims":{"app_metadata":{"company_id":"11111111-1111-4111-8111-1111111111a1"}}}'::jsonb);
  IF hook_result #>> '{claims,company_id}' IS NOT NULL THEN
    RAISE EXCEPTION 'Auth hook issued company_id without user identity';
  END IF;

  hook_result := secretary_internal.custom_access_token_hook(
    '{"user_id":"not-a-uuid","claims":{"app_metadata":{"company_id":"11111111-1111-4111-8111-1111111111a1"}}}'::jsonb);
  IF hook_result #>> '{claims,company_id}' IS NOT NULL THEN
    RAISE EXCEPTION 'Auth hook issued company_id for malformed identity';
  END IF;

  hook_result := secretary_internal.custom_access_token_hook(
    '{"user_id":"10000000-0000-4000-8000-0000000000ff","claims":{"sub":"10000000-0000-4000-8000-0000000000ff","app_metadata":{"company_id":"11111111-1111-4111-8111-1111111111a1"}}}'::jsonb);
  IF hook_result #>> '{claims,company_id}' IS NOT NULL THEN
    RAISE EXCEPTION 'Auth hook issued company_id without a membership row';
  END IF;

  IF NOT pg_catalog.has_function_privilege('supabase_auth_admin',
       'secretary_internal.custom_access_token_hook(jsonb)', 'EXECUTE') THEN
    RAISE EXCEPTION 'supabase_auth_admin cannot execute custom_access_token_hook';
  END IF;
  -- Test 1 is also blocked by schema USAGE; check the function grant itself too.
  IF pg_catalog.has_function_privilege('anon',
       'secretary_internal.custom_access_token_hook(jsonb)', 'EXECUTE')
     OR pg_catalog.has_function_privilege('authenticated',
       'secretary_internal.custom_access_token_hook(jsonb)', 'EXECUTE')
     OR pg_catalog.has_function_privilege('service_role',
       'secretary_internal.custom_access_token_hook(jsonb)', 'EXECUTE') THEN
    RAISE EXCEPTION 'custom_access_token_hook is executable by anon, authenticated or service_role';
  END IF;
END $auth_hook$;
ROLLBACK;

-- Test 4: a table that a later migration creates (migrations run as postgres) gives
-- the client API roles nothing, while the backend's service_role keeps access.
BEGIN;
CREATE TABLE public.zz_future_migration_probe (id integer PRIMARY KEY);
DO $future_tables$
BEGIN
  IF pg_catalog.has_table_privilege('anon', 'public.zz_future_migration_probe',
       'SELECT, INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER')
     OR pg_catalog.has_table_privilege('authenticated', 'public.zz_future_migration_probe',
       'SELECT, INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER') THEN
    RAISE EXCEPTION 'A newly created public table is reachable by anon or authenticated';
  END IF;
  IF NOT pg_catalog.has_table_privilege('service_role', 'public.zz_future_migration_probe', 'SELECT') THEN
    RAISE EXCEPTION 'A newly created public table is not readable by service_role';
  END IF;
  IF pg_catalog.has_table_privilege('service_role', 'public.zz_future_migration_probe', 'TRUNCATE') THEN
    RAISE EXCEPTION 'A newly created public table is truncatable by service_role';
  END IF;
  RAISE NOTICE 'PASS: production least-privilege probes (client roles denied, backend access kept, Auth hook, future tables)';
END $future_tables$;
ROLLBACK;
