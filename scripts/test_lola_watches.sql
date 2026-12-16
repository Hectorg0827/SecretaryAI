-- Only run on the disposable PostgreSQL instance in schema CI.
BEGIN;
DO $test$
DECLARE
    first_company uuid := gen_random_uuid();
    second_company uuid := gen_random_uuid();
    person uuid := gen_random_uuid();
    watch uuid := gen_random_uuid();
    role_name text;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_class WHERE oid='public.lola_watches'::regclass
                   AND relrowsecurity AND relforcerowsecurity) THEN
        RAISE EXCEPTION 'watch RLS missing';
    END IF;
    FOREACH role_name IN ARRAY ARRAY['anon','authenticated'] LOOP
        IF has_table_privilege(role_name,'public.lola_watches','SELECT,INSERT,UPDATE,DELETE,TRUNCATE')
           OR has_any_column_privilege(role_name,'public.lola_watches','SELECT,INSERT,UPDATE') THEN
            RAISE EXCEPTION 'browser access to private data';
        END IF;
    END LOOP;
    IF has_column_privilege('service_role','public.lola_watches','user_id','UPDATE')
       OR has_table_privilege('service_role','public.lola_watches','TRUNCATE')
       OR NOT has_column_privilege('service_role','public.lola_watches','data','UPDATE') THEN
        RAISE EXCEPTION 'unexpected service privileges';
    END IF;
    INSERT INTO public.companies(id,name) VALUES(first_company,'Test A'),(second_company,'Test B');
    INSERT INTO public.users(id,company_id,email,hashed_password,role)
        VALUES(person,first_company,person::text || '@example.invalid','fixture','owner');
    BEGIN
        INSERT INTO public.lola_watches(id,company_id,user_id,slot,plan,data)
            VALUES(watch,second_company,person,1,'{}','{}');
        RAISE EXCEPTION 'foreign owner accepted';
    EXCEPTION WHEN foreign_key_violation THEN NULL;
    END;
    INSERT INTO public.lola_watches(id,company_id,user_id,slot,plan,data)
        VALUES(watch,first_company,person,1,'{}','{}');
    UPDATE public.lola_watches SET revision=2 WHERE id=watch AND revision=1;
    IF NOT FOUND THEN RAISE EXCEPTION 'expected initial write'; END IF;
    UPDATE public.lola_watches SET revision=3 WHERE id=watch AND revision=1;
    IF FOUND THEN RAISE EXCEPTION 'stale write accepted'; END IF;
END
$test$;
ROLLBACK;
