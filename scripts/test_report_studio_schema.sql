-- Only for the local disposable PostgreSQL service used by the CI schema job.
\set ON_ERROR_STOP 1
BEGIN;
DO $safety$
BEGIN
  IF current_database() <> 'sai' OR current_user <> 'postgres'
     OR current_setting('server_version_num')::int / 10000 <> 17
     OR current_setting('lionbi.disposable_ci', true) IS DISTINCT FROM 'yes' THEN
    RAISE EXCEPTION 'Refusing to run outside disposable PostgreSQL 17 CI';
  END IF;
END
$safety$;

\ir ../docs/REPORT_STUDIO_SCHEMA_REVIEW_ONLY.sql

DO $access$
DECLARE
  tab text;
  client text;
  op text;
BEGIN
  FOREACH tab IN ARRAY ARRAY['public.report_source_grants','public.personal_report_definitions'] LOOP
    IF NOT (SELECT relrowsecurity FROM pg_class WHERE oid = tab::regclass) THEN
      RAISE EXCEPTION 'RLS missing on %', tab;
    END IF;
    FOREACH client IN ARRAY ARRAY['anon','authenticated'] LOOP
      FOREACH op IN ARRAY ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE'] LOOP
        IF has_table_privilege(client,tab,op) THEN
          RAISE EXCEPTION 'Unexpected % on % for %', op,tab,client;
        END IF;
      END LOOP;
    END LOOP;
    IF NOT has_table_privilege('service_role',tab,'SELECT')
       OR has_table_privilege('service_role',tab,'TRUNCATE') THEN
      RAISE EXCEPTION 'Wrong service privileges on %',tab;
    END IF;
  END LOOP;
  FOREACH op IN ARRAY ARRAY['INSERT','UPDATE','DELETE'] LOOP
    IF has_table_privilege('service_role','public.report_source_grants',op)
       OR NOT has_table_privilege('service_role','public.personal_report_definitions',op) THEN
      RAISE EXCEPTION 'Reports service permission mismatch for %',op;
    END IF;
  END LOOP;
END
$access$;

INSERT INTO public.companies(id,name) VALUES
  ('10000000-0000-4000-8000-000000000001','Reporting fixture A'),
  ('10000000-0000-4000-8000-000000000002','Reporting fixture B');
INSERT INTO public.users(id,company_id,email,hashed_password,role,is_active) VALUES
  ('20000000-0000-4000-8000-000000000001','10000000-0000-4000-8000-000000000001','report-a@example.invalid','unusable','owner',true),
  ('20000000-0000-4000-8000-000000000002','10000000-0000-4000-8000-000000000001','report-peer@example.invalid','unusable','manager',true),
  ('20000000-0000-4000-8000-000000000003','10000000-0000-4000-8000-000000000002','report-b@example.invalid','unusable','owner',true);

SET LOCAL ROLE service_role;
INSERT INTO public.personal_report_definitions(company_id,user_id,name,definition) VALUES
  ('10000000-0000-4000-8000-000000000001','20000000-0000-4000-8000-000000000001','Mine','{}'),
  ('10000000-0000-4000-8000-000000000001','20000000-0000-4000-8000-000000000002','Peer','{}'),
  ('10000000-0000-4000-8000-000000000002','20000000-0000-4000-8000-000000000003','Other','{}');
RESET ROLE;

-- Temporarily expose SELECT only inside this transaction to exercise the
-- underlying RLS policy independently of the tested client privilege denial.
GRANT SELECT ON public.personal_report_definitions TO authenticated;
SET LOCAL ROLE authenticated;
SET LOCAL request.jwt.claims = '{"company_id":"10000000-0000-4000-8000-000000000001","sub":"20000000-0000-4000-8000-000000000001"}';
DO $own$
BEGIN
  IF (SELECT count(*) FROM public.personal_report_definitions) <> 1
     OR (SELECT name FROM public.personal_report_definitions LIMIT 1) IS DISTINCT FROM 'Mine' THEN
    RAISE EXCEPTION 'Wrong owner or cross-tenant access';
  END IF;
END
$own$;
SET LOCAL request.jwt.claims = '{"company_id":"10000000-0000-4000-8000-000000000002","sub":"20000000-0000-4000-8000-000000000001"}';
DO $mismatch$
BEGIN
  IF EXISTS (SELECT FROM public.personal_report_definitions) THEN
    RAISE EXCEPTION 'User from a different company saw private definitions';
  END IF;
END
$mismatch$;
RESET ROLE;
ROLLBACK;
