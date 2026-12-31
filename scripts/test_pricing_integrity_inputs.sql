-- Disposable-database test for 20261221060000_pricing_integrity_inputs.sql.
-- Run AFTER the migration on a throwaway database. No provider calls.
\set ON_ERROR_STOP on
BEGIN;
-- Temporary non-owner probe role (rolled back with the transaction).
DO $probe$ BEGIN
 IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname='rls_probe') THEN
  CREATE ROLE rls_probe NOLOGIN NOBYPASSRLS; END IF; END $probe$;
GRANT USAGE ON SCHEMA public, auth TO rls_probe;
GRANT EXECUTE ON FUNCTION auth.jwt() TO rls_probe;
GRANT SELECT ON public.pricing_special_prices TO rls_probe;
DO $pricing_inputs_tests$
DECLARE
 a uuid; b uuid; t text; blocked boolean; seen int;
BEGIN
 FOREACH t IN ARRAY ARRAY['pricing_integrity_settings','pricing_special_prices',
   'pricing_sku_profiles','pricing_state_inputs','pricing_health_reports'] LOOP
  IF NOT (SELECT relrowsecurity FROM pg_class WHERE oid = ('public.'||t)::regclass)
  THEN RAISE EXCEPTION '% has RLS disabled', t; END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=t)
  THEN RAISE EXCEPTION '% has no tenant policy', t; END IF;
  IF has_table_privilege('anon','public.'||t,'SELECT')
  OR has_table_privilege('authenticated','public.'||t,'SELECT')
  OR has_table_privilege('authenticated','public.'||t,'INSERT')
  OR has_table_privilege('service_role','public.'||t,'DELETE')
  OR has_table_privilege('service_role','public.'||t,'TRUNCATE')
  OR has_table_privilege('authenticated','public.'||t,'TRUNCATE')
  OR NOT has_table_privilege('service_role','public.'||t,'SELECT')
  OR NOT has_table_privilege('service_role','public.'||t,'INSERT')
  THEN RAISE EXCEPTION 'Unsafe privileges on %', t; END IF;
 END LOOP;

 INSERT INTO public.companies(name) VALUES('Synthetic pricing A') RETURNING id INTO a;
 INSERT INTO public.companies(name) VALUES('Synthetic pricing B') RETURNING id INTO b;

 INSERT INTO public.pricing_special_prices(company_id,customer_ref,sku,special_price_per_case,starts_on)
 VALUES(a,'cust-1','RUM',90.5,'2026-01-01');
 INSERT INTO public.pricing_special_prices(company_id,customer_ref,sku,special_price_per_case,starts_on)
 VALUES(b,'cust-9','GIN',10,'2026-01-01');

 blocked:=false;
 BEGIN
  INSERT INTO public.pricing_special_prices(company_id,customer_ref,sku,special_price_per_case,starts_on,ends_on)
  VALUES(a,'cust-1','RUM',1,'2026-02-01','2026-01-01');
 EXCEPTION WHEN check_violation THEN blocked:=true; END;
 IF NOT blocked THEN RAISE EXCEPTION 'End date before start accepted'; END IF;

 blocked:=false;
 BEGIN
  INSERT INTO public.pricing_special_prices(company_id,customer_ref,sku,special_price_per_case,starts_on,status)
  VALUES(a,'cust-1','RUM',1,'2026-02-01','ended');
 EXCEPTION WHEN check_violation THEN blocked:=true; END;
 IF NOT blocked THEN RAISE EXCEPTION 'Ended deal without ended_at accepted'; END IF;

 blocked:=false;
 BEGIN
  INSERT INTO public.pricing_state_inputs(company_id,state_code) VALUES(a,'fl');
 EXCEPTION WHEN check_violation THEN blocked:=true; END;
 IF NOT blocked THEN RAISE EXCEPTION 'Lower-case state code accepted'; END IF;

 blocked:=false;
 BEGIN
  INSERT INTO public.pricing_health_reports(company_id,report_month,payload) VALUES(a,'2026-11-15','{}');
 EXCEPTION WHEN check_violation THEN blocked:=true; END;
 IF NOT blocked THEN RAISE EXCEPTION 'Mid-month report accepted'; END IF;

 blocked:=false;
 BEGIN
  INSERT INTO public.pricing_integrity_settings(company_id,invoice_quantity_unit) VALUES(a,'pallet');
 EXCEPTION WHEN check_violation THEN blocked:=true; END;
 IF NOT blocked THEN RAISE EXCEPTION 'Unknown invoice unit accepted'; END IF;

 -- Tenant policy: a JWT for company A sees only company A's deal.
 PERFORM set_config('request.jwt.claims', json_build_object('company_id', a)::text, true);
 EXECUTE 'SET LOCAL ROLE rls_probe';
 SELECT count(*) INTO seen FROM public.pricing_special_prices;
 EXECUTE 'RESET ROLE';
 IF seen <> 1 THEN RAISE EXCEPTION 'Tenant policy leaked rows: %', seen; END IF;
END
$pricing_inputs_tests$;
ROLLBACK;
