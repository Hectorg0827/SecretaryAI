-- Run only against the disposable database after the field sales migration.
\set ON_ERROR_STOP 1
BEGIN;
DO $test$
DECLARE
 tenant uuid := gen_random_uuid();
 rep uuid := gen_random_uuid();
 visit uuid := gen_random_uuid();
 r text;
 t text;
BEGIN
 INSERT INTO public.companies(id,name) VALUES (tenant,'Field A');
 INSERT INTO public.users(id,company_id,email,hashed_password,role) VALUES (rep,tenant,rep::text||'@example.test','unused','sales_rep');
 BEGIN
   INSERT INTO public.field_settings VALUES (tenant,'other','x','{}');
   RAISE EXCEPTION 'unknown kind allowed';
 EXCEPTION WHEN check_violation THEN NULL; END;
 SET LOCAL ROLE service_role;
 INSERT INTO public.field_visits(company_id,id,account,author,data) VALUES (tenant,visit,'a1',rep,'{"notes":"first"}');
 INSERT INTO public.field_visits(company_id,id,account,author,data) VALUES (tenant,visit,'a1',rep,'{"notes":"again"}')
   ON CONFLICT (company_id,id) DO NOTHING;
 IF (SELECT string_agg(data->>'notes',',') FROM public.field_visits WHERE company_id=tenant) <> 'first' THEN
   RAISE EXCEPTION 'saving twice changed the visit'; END IF;
 RESET ROLE;
 FOREACH t IN ARRAY ARRAY['public.field_settings','public.field_visits'] LOOP
   FOREACH r IN ARRAY ARRAY['anon','authenticated'] LOOP
     IF has_table_privilege(r,t,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE') THEN RAISE EXCEPTION 'unsafe client grants on %',t; END IF;
   END LOOP;
   IF has_table_privilege('service_role',t,'DELETE,TRUNCATE') THEN RAISE EXCEPTION 'unsafe delete on %',t; END IF;
   IF NOT (SELECT relrowsecurity FROM pg_class WHERE oid=t::regclass) THEN RAISE EXCEPTION 'no row security on %',t; END IF;
 END LOOP;
 IF has_table_privilege('service_role','public.field_visits','UPDATE') THEN RAISE EXCEPTION 'visits can be changed'; END IF;
END $test$;
ROLLBACK;
