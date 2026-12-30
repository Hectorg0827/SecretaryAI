-- Run only against the disposable database after the order entry migration.
\set ON_ERROR_STOP 1
BEGIN;
DO $test$
DECLARE
 tenant uuid := gen_random_uuid();
 one uuid;
 two uuid;
BEGIN
 INSERT INTO public.companies(id,name) VALUES (tenant,'Orders A');
 INSERT INTO public.order_entry_settings(company_id) VALUES (tenant);
 IF EXISTS (SELECT FROM public.order_entry_settings WHERE company_id=tenant
            AND (collect_on OR send_desk_orders OR send_rep_orders OR check_back_emails)) THEN
   RAISE EXCEPTION 'order entry must start switched off'; END IF;
 BEGIN
   UPDATE public.order_entry_settings SET collect_times='[]' WHERE company_id=tenant;
   RAISE EXCEPTION 'empty time list allowed';
 EXCEPTION WHEN check_violation THEN NULL; END;
 INSERT INTO public.order_queue(company_id,source,source_ref) VALUES (tenant,'email','m1') RETURNING id INTO one;
 INSERT INTO public.order_queue(company_id,source,source_ref) VALUES (tenant,'email','m2') RETURNING id INTO two;
 BEGIN
   UPDATE public.order_queue SET entry_state='entered' WHERE id=one;
   RAISE EXCEPTION 'entered without a QuickBooks number allowed';
 EXCEPTION WHEN check_violation THEN NULL; END;
 UPDATE public.order_queue SET entry_state='entered',entered_at=now(),qb_estimate_id='77' WHERE id=one;
 BEGIN
   UPDATE public.order_queue SET entry_state='entered',entered_at=now(),qb_estimate_id='77' WHERE id=two;
   RAISE EXCEPTION 'one estimate on two orders allowed';
 EXCEPTION WHEN unique_violation THEN NULL; END;
 IF has_table_privilege('authenticated','public.order_entry_settings','SELECT')
    OR has_table_privilege('anon','public.order_entry_settings','SELECT')
    OR has_table_privilege('service_role','public.order_entry_settings','DELETE')
    OR has_table_privilege('service_role','public.order_entry_settings','TRUNCATE') THEN
   RAISE EXCEPTION 'unsafe grants'; END IF;
END $test$;
ROLLBACK;
