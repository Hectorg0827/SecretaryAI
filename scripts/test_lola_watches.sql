-- Only run on the disposable PostgreSQL instance in schema CI.
BEGIN;
DO $test$
DECLARE
    first_company uuid := gen_random_uuid();
    second_company uuid := gen_random_uuid();
    person uuid := gen_random_uuid();
    peer uuid := gen_random_uuid();
    foreign_user uuid := gen_random_uuid();
    watch uuid := gen_random_uuid();
    role_name text;
    project text := 'abcdefghijklmnopqrst';
    payload jsonb := jsonb_build_object('slot',1,'plan','{}'::jsonb,'data','{}'::jsonb,
                                       'due_at', now(), 'paused', false);
    fn regprocedure := 'public.lola_watch_access(text,uuid,uuid,text,uuid,integer,jsonb)'::regprocedure;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_class WHERE oid='public.lola_watches'::regclass
                   AND relrowsecurity AND relforcerowsecurity) THEN
        RAISE EXCEPTION 'watch RLS missing';
    END IF;
    FOREACH role_name IN ARRAY ARRAY['anon','authenticated','service_role'] LOOP
        IF has_table_privilege(role_name,'public.lola_watches','SELECT,INSERT,UPDATE,DELETE,TRUNCATE')
           OR has_any_column_privilege(role_name,'public.lola_watches','SELECT,INSERT,UPDATE')
           OR has_schema_privilege(role_name, 'lola_pilot', 'USAGE')
           OR has_function_privilege(role_name,fn,'EXECUTE') <> (role_name = 'service_role') THEN
            RAISE EXCEPTION 'unexpected watch privileges for %', role_name;
        END IF;
    END LOOP;
    INSERT INTO public.companies(id,name) VALUES(first_company,'Test A'),(second_company,'Test B');
    INSERT INTO public.users(id,company_id,email,hashed_password,role)
        VALUES(person,first_company,person::text || '@example.invalid','fixture','owner'),
              (peer,first_company,peer::text || '@example.invalid','fixture','manager'),
              (foreign_user,second_company,foreign_user::text || '@example.invalid','fixture','owner');
    BEGIN
        INSERT INTO public.lola_watches(id,company_id,user_id,slot,plan,data)
            VALUES(watch,second_company,person,1,'{}','{}');
        RAISE EXCEPTION 'foreign owner accepted';
    EXCEPTION WHEN foreign_key_violation THEN NULL;
    END;
    BEGIN
        PERFORM public.lola_watch_access(project,first_company,person,'list',null,null,'{}');
        RAISE EXCEPTION 'missing deployment approval accepted';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    INSERT INTO lola_pilot.scope(project_ref,company_id) VALUES(project,first_company);
    SET LOCAL ROLE service_role;
    BEGIN
        PERFORM public.lola_watch_access(project,second_company,foreign_user,'list',null,null,'{}');
        RAISE EXCEPTION 'unapproved company accepted';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        PERFORM public.lola_watch_access('wrongproject',first_company,person,'due',null,null,'{}');
        RAISE EXCEPTION 'unapproved project accepted';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        PERFORM public.lola_watch_access(project,first_company,foreign_user,'create',watch,null,payload);
        RAISE EXCEPTION 'unapproved owner accepted';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    PERFORM 1 FROM public.lola_watch_access(project,first_company,person,'create',watch,null,payload) r
      WHERE r->>'id' = watch::text;
    IF NOT FOUND THEN RAISE EXCEPTION 'expected create'; END IF;
    IF EXISTS(SELECT FROM public.lola_watch_access(project,first_company,peer,'list',null,null,'{}'))
       OR EXISTS(SELECT FROM public.lola_watch_access(project,first_company,peer,'save',watch,1,payload))
       OR EXISTS(SELECT FROM public.lola_watch_access(project,first_company,peer,'remove',watch,1,'{}')) THEN
        RAISE EXCEPTION 'peer access accepted';
    END IF;
    PERFORM 1 FROM public.lola_watch_access(project,first_company,NULL,'due',null,null,
        jsonb_build_object('before',now())) r WHERE r->>'id' = watch::text AND NOT (r ? 'data' OR r ? 'plan');
    IF NOT FOUND THEN RAISE EXCEPTION 'scheduler keys unavailable'; END IF;
    PERFORM 1 FROM public.lola_watch_access(project,first_company,person,'save',watch,1,payload) r
      WHERE r->>'revision' = '2';
    IF NOT FOUND THEN RAISE EXCEPTION 'expected initial write'; END IF;
    IF EXISTS(SELECT FROM public.lola_watch_access(project,first_company,person,'save',watch,1,payload)) THEN
        RAISE EXCEPTION 'stale write accepted';
    END IF;
    PERFORM 1 FROM public.lola_watch_access(project,first_company,person,'remove',watch,2,'{}') r
      WHERE r = jsonb_build_object('id',watch);
    IF NOT FOUND THEN RAISE EXCEPTION 'removal receipt missing'; END IF;
    IF EXISTS(SELECT FROM public.lola_watch_access(project,first_company,person,'remove',watch,2,'{}')) THEN
        RAISE EXCEPTION 'duplicate removal accepted';
    END IF;
    RESET ROLE;
END
$test$;
ROLLBACK;
