-- Disposable-database probes for 20261221110100_team_workspace.sql.
-- Run only against a throwaway PostgreSQL after the migration is applied.
\set ON_ERROR_STOP on
BEGIN;
INSERT INTO public.companies (id, name) VALUES
  ('00000000-0000-0000-0000-00000000000a', 'Synthetic A'), ('00000000-0000-0000-0000-00000000000b', 'Synthetic B');
INSERT INTO public.users (id, company_id, role, email, hashed_password) VALUES
  ('00000000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-00000000000a', 'owner', 'a1@example.invalid', 'x'),
  ('00000000-0000-0000-0000-0000000000a2', '00000000-0000-0000-0000-00000000000a', 'warehouse', 'a2@example.invalid', 'x'),
  ('00000000-0000-0000-0000-0000000000b1', '00000000-0000-0000-0000-00000000000b', 'owner', 'b1@example.invalid', 'x');

INSERT INTO public.team_tasks (id, company_id, title, assigned_to, created_by)
VALUES ('00000000-0000-0000-0000-0000000000f1', '00000000-0000-0000-0000-00000000000a',
        'Count bay 3', '00000000-0000-0000-0000-0000000000a2', '00000000-0000-0000-0000-0000000000a1');

DO $probe$
BEGIN
  -- Cross-tenant assignee is refused.
  BEGIN
    INSERT INTO public.team_tasks (company_id, title, assigned_to)
    VALUES ('00000000-0000-0000-0000-00000000000a', 'x', '00000000-0000-0000-0000-0000000000b1');
    RAISE EXCEPTION 'FAIL: cross-tenant assignee accepted';
  EXCEPTION WHEN raise_exception THEN
    IF SQLERRM LIKE 'FAIL%' THEN RAISE; END IF;
  END;
  -- Follow-up cannot point at another tenant's task.
  BEGIN
    INSERT INTO public.team_tasks (company_id, title, assigned_to, follow_up_of)
    VALUES ('00000000-0000-0000-0000-00000000000b', 'x', '00000000-0000-0000-0000-0000000000b1',
            '00000000-0000-0000-0000-0000000000f1');
    RAISE EXCEPTION 'FAIL: cross-tenant follow-up accepted';
  EXCEPTION WHEN foreign_key_violation THEN NULL;
  END;
  -- done requires completed_at.
  BEGIN
    UPDATE public.team_tasks SET status = 'done' WHERE id = '00000000-0000-0000-0000-0000000000f1';
    RAISE EXCEPTION 'FAIL: done without completed_at';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  -- Lola alert tasks need a source reference and are de-duplicated.
  BEGIN
    INSERT INTO public.team_tasks (company_id, title, assigned_to, source)
    VALUES ('00000000-0000-0000-0000-00000000000a', 'x', '00000000-0000-0000-0000-0000000000a2', 'lola_alert');
    RAISE EXCEPTION 'FAIL: alert task without source_ref';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  INSERT INTO public.team_tasks (company_id, title, assigned_to, source, source_ref)
  VALUES ('00000000-0000-0000-0000-00000000000a', 'Low stock', '00000000-0000-0000-0000-0000000000a2', 'lola_alert', 'inv:SKU1');
  BEGIN
    INSERT INTO public.team_tasks (company_id, title, assigned_to, source, source_ref)
    VALUES ('00000000-0000-0000-0000-00000000000a', 'Low stock', '00000000-0000-0000-0000-0000000000a2', 'lola_alert', 'inv:SKU1');
    RAISE EXCEPTION 'FAIL: duplicate live alert task';
  EXCEPTION WHEN unique_violation THEN NULL;
  END;
  -- Knowledge doc author from another tenant is refused.
  BEGIN
    INSERT INTO public.knowledge_docs (company_id, title, body, created_by)
    VALUES ('00000000-0000-0000-0000-00000000000a', 't', 'b', '00000000-0000-0000-0000-0000000000b1');
    RAISE EXCEPTION 'FAIL: cross-tenant doc author accepted';
  EXCEPTION WHEN raise_exception THEN
    IF SQLERRM LIKE 'FAIL%' THEN RAISE; END IF;
  END;
  -- Privileges: browser roles have nothing; RLS on; no TRUNCATE/DELETE for service_role.
  IF EXISTS (
    SELECT 1 FROM unnest(ARRAY['team_tasks','team_task_events','onboarding_templates',
      'onboarding_assignments','onboarding_item_completions','knowledge_docs','office_templates']) t
    WHERE has_table_privilege('anon', 'public.' || t, 'SELECT')
       OR has_table_privilege('authenticated', 'public.' || t, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE')
       OR has_table_privilege('service_role', 'public.' || t, 'TRUNCATE,DELETE')
       OR NOT (SELECT relrowsecurity FROM pg_class WHERE oid = ('public.' || t)::regclass)
       OR NOT EXISTS (SELECT 1 FROM pg_policies WHERE tablename = t AND policyname = 'company_isolation')
  ) THEN
    RAISE EXCEPTION 'FAIL: privilege or RLS probe';
  END IF;
  IF has_table_privilege('service_role', 'public.team_task_events', 'UPDATE') THEN
    RAISE EXCEPTION 'FAIL: task history is not append-only';
  END IF;
END
$probe$;

-- RLS: authenticated tenant A sees only its own rows when given SELECT.
GRANT SELECT ON public.team_tasks TO authenticated;
SET LOCAL ROLE authenticated;
SELECT set_config('request.jwt.claims', '{"company_id":"00000000-0000-0000-0000-00000000000b"}', true);
DO $rls$ BEGIN
  IF (SELECT count(*) FROM public.team_tasks) <> 0 THEN RAISE EXCEPTION 'FAIL: RLS leak'; END IF;
END $rls$;
RESET ROLE;
ROLLBACK;
\echo 'PASS: team workspace schema probes'
