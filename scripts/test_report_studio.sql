-- Run only against the disposable database after the Report Studio migration.
\set ON_ERROR_STOP 1
BEGIN;
DO $test$
DECLARE
 tenant uuid := gen_random_uuid();
 boss uuid := gen_random_uuid();
 rep uuid := gen_random_uuid();
 r text;
 t text;
BEGIN
 INSERT INTO public.companies(id,name) VALUES (tenant,'Reports A');
 INSERT INTO public.users(id,company_id,email,hashed_password,role) VALUES
   (boss,tenant,boss::text||'@example.test','unused','owner'), (rep,tenant,rep::text||'@example.test','unused','sales_rep');
 IF EXISTS (SELECT 1 FROM public.report_access WHERE company_id=tenant) THEN RAISE EXCEPTION 'someone starts with a report'; END IF;
 SET LOCAL ROLE service_role;
 INSERT INTO public.report_access(company_id,user_id,report,role,granted_by) VALUES (tenant,rep,'sales','sales_rep',boss);
 BEGIN
   INSERT INTO public.report_access(company_id,user_id,report,role,granted_by) VALUES (tenant,rep,'profit','sales_rep',boss);
   RAISE EXCEPTION 'a sales rep was given profit';
 EXCEPTION WHEN check_violation THEN NULL; END;
 BEGIN
   INSERT INTO public.report_access(company_id,user_id,report,role,granted_by) VALUES (tenant,rep,'payroll','manager',boss);
   RAISE EXCEPTION 'unknown report allowed';
 EXCEPTION WHEN check_violation THEN NULL; END;
 DELETE FROM public.report_access WHERE company_id=tenant AND user_id=rep;
 INSERT INTO public.saved_reports(company_id,user_id,name,definition) VALUES (tenant,rep,'Mine','{}');
 RESET ROLE;
 DELETE FROM public.users WHERE id=rep;
 IF EXISTS (SELECT 1 FROM public.saved_reports WHERE company_id=tenant) THEN RAISE EXCEPTION 'saved report outlived its person'; END IF;
 FOREACH t IN ARRAY ARRAY['public.report_access','public.saved_reports'] LOOP
   FOREACH r IN ARRAY ARRAY['anon','authenticated'] LOOP
     IF has_table_privilege(r,t,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE') THEN RAISE EXCEPTION 'unsafe client grants on %',t; END IF;
   END LOOP;
   IF has_table_privilege('service_role',t,'TRUNCATE') THEN RAISE EXCEPTION 'unsafe truncate on %',t; END IF;
   IF NOT (SELECT relrowsecurity FROM pg_class WHERE oid=t::regclass) THEN RAISE EXCEPTION 'no row security on %',t; END IF;
 END LOOP;
END $test$;
ROLLBACK;
