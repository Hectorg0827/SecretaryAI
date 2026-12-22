-- Disposable PostgreSQL checks for 20261221140000_brand_portfolio_intelligence.sql.
DO $t$
DECLARE
  t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['brand_promotions','supplier_profiles','customer_channel_assignments','brand_evaluations'] LOOP
    IF NOT (SELECT relrowsecurity FROM pg_class WHERE oid = ('public.' || t)::regclass) THEN
      RAISE EXCEPTION 'RLS must be enabled on %', t;
    END IF;
    IF has_table_privilege('anon', 'public.' || t, 'SELECT')
       OR has_table_privilege('authenticated', 'public.' || t, 'SELECT')
       OR has_table_privilege('authenticated', 'public.' || t, 'INSERT') THEN
      RAISE EXCEPTION 'Browser roles must not access %', t;
    END IF;
    IF has_table_privilege('service_role', 'public.' || t, 'DELETE')
       OR has_table_privilege('service_role', 'public.' || t, 'TRUNCATE') THEN
      RAISE EXCEPTION 'service_role must not delete or truncate %', t;
    END IF;
    IF NOT has_table_privilege('service_role', 'public.' || t, 'SELECT')
       OR NOT has_table_privilege('service_role', 'public.' || t, 'INSERT') THEN
      RAISE EXCEPTION 'service_role needs select/insert on %', t;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE tablename = t AND qual LIKE '%company_id%') THEN
      RAISE EXCEPTION 'Tenant company_id policy missing on %', t;
    END IF;
  END LOOP;
  IF has_table_privilege('service_role', 'public.brand_evaluations', 'UPDATE') THEN
    RAISE EXCEPTION 'brand_evaluations must be append-only';
  END IF;
END $t$;

BEGIN;
INSERT INTO companies(id, name) VALUES ('99999999-9999-4999-8999-999999999991', '__bpi_test');
INSERT INTO brand_promotions(company_id, name, brand, kind, start_date, end_date, allowance_per_case)
  VALUES ('99999999-9999-4999-8999-999999999991', 'Spring DA', 'Valley', 'depletion_allowance',
          '2026-03-01', '2026-03-31', 2.5);
DO $c$
BEGIN
  BEGIN
    INSERT INTO brand_promotions(company_id, name, brand, kind, start_date, end_date)
      VALUES ('99999999-9999-4999-8999-999999999991', 'Backwards', 'Valley', 'display',
              '2026-03-31', '2026-03-01');
    RAISE EXCEPTION 'end before start accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  BEGIN
    INSERT INTO brand_promotions(company_id, name, kind, start_date, end_date)
      VALUES ('99999999-9999-4999-8999-999999999991', 'No scope', 'display', '2026-03-01', '2026-03-02');
    RAISE EXCEPTION 'promotion without brand or items accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  BEGIN
    INSERT INTO brand_promotions(company_id, name, brand, kind, start_date, end_date, fixed_cost)
      VALUES ('99999999-9999-4999-8999-999999999991', 'Neg', 'V', 'display', '2026-03-01', '2026-03-02', -1);
    RAISE EXCEPTION 'negative cost accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  BEGIN
    INSERT INTO customer_channel_assignments(company_id, customer_id, channel)
      VALUES ('99999999-9999-4999-8999-999999999991', 'C1', 'airport');
    RAISE EXCEPTION 'unknown channel accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  BEGIN
    INSERT INTO supplier_profiles(company_id, supplier_ref, promised_lead_days)
      VALUES ('99999999-9999-4999-8999-999999999991', 'Bodega', 0);
    RAISE EXCEPTION 'zero lead time accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  BEGIN
    INSERT INTO brand_evaluations(company_id, candidate_name, decision, total_score, inputs, result)
      VALUES ('99999999-9999-4999-8999-999999999991', 'X', 'maybe', 50, '{}', '{}');
    RAISE EXCEPTION 'unknown decision accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
END $c$;
INSERT INTO supplier_profiles(company_id, supplier_ref, promised_lead_days)
  VALUES ('99999999-9999-4999-8999-999999999991', 'Bodega', 45);
INSERT INTO customer_channel_assignments(company_id, customer_id, channel)
  VALUES ('99999999-9999-4999-8999-999999999991', 'C1', 'on_premise');
INSERT INTO brand_evaluations(company_id, candidate_name, decision, total_score, inputs, result)
  VALUES ('99999999-9999-4999-8999-999999999991', 'Reserva', 'accept', 82.5, '{}', '{}');
ROLLBACK;
