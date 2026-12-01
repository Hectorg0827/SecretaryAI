-- Disposable PostgreSQL checks for product_brand_overrides (run after the migration).
DO $t$
BEGIN
  IF NOT (SELECT relrowsecurity FROM pg_class WHERE oid = 'public.product_brand_overrides'::regclass) THEN
    RAISE EXCEPTION 'RLS must be enabled on product_brand_overrides';
  END IF;
  IF has_table_privilege('anon', 'public.product_brand_overrides', 'SELECT')
     OR has_table_privilege('authenticated', 'public.product_brand_overrides', 'SELECT')
     OR has_table_privilege('authenticated', 'public.product_brand_overrides', 'INSERT') THEN
    RAISE EXCEPTION 'Browser roles must not access product_brand_overrides';
  END IF;
  IF has_table_privilege('service_role', 'public.product_brand_overrides', 'DELETE')
     OR has_table_privilege('service_role', 'public.product_brand_overrides', 'TRUNCATE') THEN
    RAISE EXCEPTION 'service_role must not delete brand overrides';
  END IF;
  IF NOT has_table_privilege('service_role', 'public.product_brand_overrides', 'SELECT')
     OR NOT has_table_privilege('service_role', 'public.product_brand_overrides', 'INSERT')
     OR NOT has_table_privilege('service_role', 'public.product_brand_overrides', 'UPDATE') THEN
    RAISE EXCEPTION 'service_role needs select/insert/update on brand overrides';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_policies WHERE tablename = 'product_brand_overrides') THEN
    RAISE EXCEPTION 'No RLS policies expected (server-only access)';
  END IF;
END $t$;

BEGIN;
INSERT INTO companies(id, name) VALUES ('99999999-9999-4999-8999-999999999990', '__brand_test');
INSERT INTO product_brand_overrides(company_id, item_id, brand)
  VALUES ('99999999-9999-4999-8999-999999999990', '12', 'Patrón');
DO $c$
BEGIN
  BEGIN
    INSERT INTO product_brand_overrides(company_id, item_id, brand)
      VALUES ('99999999-9999-4999-8999-999999999990', '13', '   ');
    RAISE EXCEPTION 'blank brand accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
END $c$;
UPDATE product_brand_overrides SET brand = NULL
  WHERE company_id = '99999999-9999-4999-8999-999999999990' AND item_id = '12';
ROLLBACK;
