-- Run only against the disposable database after the supplier orders migration.
\set ON_ERROR_STOP 1
BEGIN;
DO $test$
DECLARE
 tenant uuid := gen_random_uuid();
 one uuid;
 t text;
BEGIN
 INSERT INTO public.companies(id,name) VALUES (tenant,'Orders A');
 INSERT INTO public.supplier_order_settings(company_id) VALUES (tenant);
 IF EXISTS (SELECT FROM public.supplier_order_settings WHERE company_id=tenant AND send_on) THEN
   RAISE EXCEPTION 'supplier orders must start switched off'; END IF;
 INSERT INTO public.supplier_orders(company_id,source_ref,asked) VALUES (tenant,'typed-0001','{}') RETURNING id INTO one;
 BEGIN
   INSERT INTO public.supplier_orders(company_id,source_ref,asked) VALUES (tenant,'typed-0001','{}');
   RAISE EXCEPTION 'the same order was saved twice';
 EXCEPTION WHEN unique_violation THEN NULL; END;
 BEGIN
   UPDATE public.supplier_orders SET status='sending' WHERE id=one;
   RAISE EXCEPTION 'sending without what was approved allowed';
 EXCEPTION WHEN check_violation THEN NULL; END;
 BEGIN
   UPDATE public.supplier_orders SET status='sent', approved='{}' WHERE id=one;
   RAISE EXCEPTION 'sent without a purchase order allowed';
 EXCEPTION WHEN check_violation THEN NULL; END;
 UPDATE public.supplier_orders SET status='sent', approved='{}', qb_po_id='9', sent_to='a@b.example', sent_on='2026-12-30', expected_by='2027-01-04' WHERE id=one;
 BEGIN
   UPDATE public.supplier_orders SET status='received' WHERE id=one;
   RAISE EXCEPTION 'received without a date allowed';
 EXCEPTION WHEN check_violation THEN NULL; END;
 FOREACH t IN ARRAY ARRAY['public.supplier_orders','public.supplier_order_settings'] LOOP
   IF has_table_privilege('authenticated',t,'SELECT') OR has_table_privilege('anon',t,'SELECT') OR has_table_privilege('service_role',t,'DELETE') THEN
     RAISE EXCEPTION 'unsafe grants on %', t; END IF;
 END LOOP;
END $test$;
ROLLBACK;
