-- Run only against the disposable database after the sales copy migration.
\set ON_ERROR_STOP 1
BEGIN;
-- Supabase gives the API role these on every table; here only what the test needs.
GRANT SELECT, UPDATE ON public.companies TO service_role;
DO $test$
DECLARE
 a uuid := gen_random_uuid();
 b uuid := gen_random_uuid();
 r text;
 t text;
 bad text;
BEGIN
 INSERT INTO public.companies(id,name,qb_type,qbo_realm_id,qb_connection_status) VALUES
   (a,'Copy A','online','111','connected'), (b,'Copy B','online','222','connected');
 SET LOCAL ROLE service_role;

 -- Only for the QuickBooks company that is connected.
 BEGIN
   INSERT INTO public.sales_copy(company_id,realm_id) VALUES (a,'222');
   RAISE EXCEPTION 'a copy was started for another QuickBooks company';
 EXCEPTION WHEN check_violation THEN NULL; END;
 INSERT INTO public.sales_copy(company_id,realm_id) VALUES (a,'111'),(b,'222');
 BEGIN
   UPDATE public.sales_copy SET realm_id='222' WHERE company_id=a;
   RAISE EXCEPTION 'a copy was moved to another QuickBooks company';
 EXCEPTION WHEN check_violation THEN NULL; END;
 BEGIN
   UPDATE public.sales_copy SET covers_from='2025-01-01' WHERE company_id=a;
   RAISE EXCEPTION 'a copy was called complete without a time';
 EXCEPTION WHEN check_violation THEN NULL; END;

 INSERT INTO public.sales_copy_documents(company_id,realm_id,kind,qb_id,txn_date,customer_id,customer_name,status,total,balance,lines)
 VALUES (a,'111','invoice','1','2026-12-31','c','Store','open',1234567.89,0.1,'[{"item_id":"5","quantity":"2","amount":"10.10"}]'),
        (b,'222','invoice','1','2026-12-31','c','Store','open',5,5,'[]');
 INSERT INTO public.sales_copy_payments(company_id,realm_id,qb_id,customer_id,paid_date,amount,invoice_ids)
 VALUES (a,'111','9','c','2026-12-31',10.10,'{1}'), (b,'222','9','c','2026-12-31',5,'{1}');
 IF (SELECT total::text||' '||balance::text FROM public.sales_copy_documents WHERE company_id=a) <> '1234567.89 0.1' THEN
   RAISE EXCEPTION 'money is not exact'; END IF;
 FOREACH bad IN ARRAY ARRAY['NaN','Infinity','1e15'] LOOP
   BEGIN
     UPDATE public.sales_copy_documents SET total=bad::numeric WHERE company_id=a;
     RAISE EXCEPTION 'total % was saved',bad;
   EXCEPTION WHEN check_violation THEN NULL; END;
 END LOOP;
 BEGIN
   INSERT INTO public.sales_copy_documents(company_id,realm_id,kind,qb_id,txn_date,customer_id,customer_name,status,total)
   VALUES (a,'111','invoice','2','2026-12-31','c','Store','open',1);
   RAISE EXCEPTION 'an invoice was saved without what is still owed';
 EXCEPTION WHEN check_violation THEN NULL; END;

 -- An expired sign-in or a renewed token keeps the copy.
 UPDATE public.companies SET qb_connection_status='error', qbo_access_token='new' WHERE id=a;
 IF NOT EXISTS (SELECT FROM public.sales_copy WHERE company_id=a) THEN RAISE EXCEPTION 'an expired sign-in erased the copy'; END IF;

 -- Exactly what Disconnect writes. Everything of this company goes, nothing of the other.
 UPDATE public.companies SET qb_connection_status='disconnected', qbo_realm_id=NULL WHERE id=a;
 IF EXISTS (SELECT FROM public.sales_copy WHERE company_id=a)
    OR EXISTS (SELECT FROM public.sales_copy_documents WHERE company_id=a)
    OR EXISTS (SELECT FROM public.sales_copy_payments WHERE company_id=a) THEN
   RAISE EXCEPTION 'disconnecting left part of the copy'; END IF;
 IF (SELECT count(*) FROM public.sales_copy_documents WHERE company_id=b) <> 1
    OR (SELECT count(*) FROM public.sales_copy_payments WHERE company_id=b) <> 1 THEN
   RAISE EXCEPTION 'another company lost its copy'; END IF;

 -- A download still running after the disconnect cannot save anything.
 BEGIN
   INSERT INTO public.sales_copy(company_id,realm_id) VALUES (a,'111');
   RAISE EXCEPTION 'a copy was started without QuickBooks';
 EXCEPTION WHEN check_violation THEN NULL; END;
 BEGIN
   INSERT INTO public.sales_copy_payments(company_id,realm_id,qb_id,customer_id,paid_date,amount) VALUES (a,'111','10','c','2026-12-31',1);
   RAISE EXCEPTION 'a payment was saved after the disconnect';
 EXCEPTION WHEN foreign_key_violation THEN NULL; END;

 -- Connecting a different QuickBooks company erases the old copy, and its late writes fail.
 UPDATE public.companies SET qbo_realm_id='333' WHERE id=b;
 IF EXISTS (SELECT FROM public.sales_copy_documents WHERE company_id=b) THEN RAISE EXCEPTION 'the old company''s sales stayed'; END IF;
 INSERT INTO public.sales_copy(company_id,realm_id) VALUES (b,'333');
 BEGIN
   INSERT INTO public.sales_copy_payments(company_id,realm_id,qb_id,customer_id,paid_date,amount) VALUES (b,'222','10','c','2026-12-31',1);
   RAISE EXCEPTION 'sales of the old company mixed with the new one';
 EXCEPTION WHEN foreign_key_violation THEN NULL; END;
 RESET ROLE;

 FOREACH t IN ARRAY ARRAY['public.sales_copy','public.sales_copy_documents','public.sales_copy_payments'] LOOP
   FOREACH r IN ARRAY ARRAY['anon','authenticated'] LOOP
     IF has_table_privilege(r,t,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE') THEN RAISE EXCEPTION 'unsafe client grants on %',t; END IF;
   END LOOP;
   IF has_table_privilege('service_role',t,'TRUNCATE') THEN RAISE EXCEPTION 'unsafe truncate on %',t; END IF;
   IF NOT (SELECT relrowsecurity FROM pg_class WHERE oid=t::regclass) THEN RAISE EXCEPTION 'no row security on %',t; END IF;
 END LOOP;
 FOREACH r IN ARRAY ARRAY['anon','authenticated','service_role'] LOOP
   IF has_function_privilege(r,'public.erase_sales_copy()','EXECUTE') THEN RAISE EXCEPTION '% can call the erase function',r; END IF;
 END LOOP;

 -- Even if a browser role were given read access by mistake, it sees only its own company.
 GRANT SELECT ON public.sales_copy TO authenticated;
 PERFORM set_config('request.jwt.claims', json_build_object('company_id',a)::text, true);
 SET LOCAL ROLE authenticated;
 IF EXISTS (SELECT FROM public.sales_copy) THEN RAISE EXCEPTION 'one company can see another'; END IF;
 PERFORM set_config('request.jwt.claims', json_build_object('company_id',b)::text, true);
 IF (SELECT count(*) FROM public.sales_copy) <> 1 THEN RAISE EXCEPTION 'a company cannot see its own copy'; END IF;
 RESET ROLE;

 DELETE FROM public.companies WHERE id=b;
 IF EXISTS (SELECT FROM public.sales_copy WHERE company_id=b) THEN RAISE EXCEPTION 'the copy outlived its company'; END IF;
END $test$;
ROLLBACK;
