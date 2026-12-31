-- Disposable PostgreSQL ONLY. Synthetic fixtures, rolled back.
-- Verifies 20261221071000: RLS, no client grants, append-only lot ledger,
-- exact quantities, RESTRICT on company delete, idempotency.
\set ON_ERROR_STOP on
BEGIN;
\i backend/supabase/migrations/20261221071000_import_inventory_traceability.sql
-- Idempotent re-application.
\i backend/supabase/migrations/20261221071000_import_inventory_traceability.sql

DO $shape$
DECLARE t text; r text;
BEGIN
  FOREACH t IN ARRAY ARRAY['inventory_lot_movements','sku_supply_profiles','vessel_tracking_subscriptions']
  LOOP
    IF NOT (SELECT relrowsecurity FROM pg_class WHERE oid=('public.'||t)::regclass) THEN
      RAISE EXCEPTION 'RLS disabled on %', t;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname='public' AND tablename=t
                    AND qual LIKE '%company_id%') THEN
      RAISE EXCEPTION 'Missing tenant policy on %', t;
    END IF;
    FOREACH r IN ARRAY ARRAY['anon','authenticated']
    LOOP
      IF has_table_privilege(r, 'public.'||t, 'SELECT') OR has_table_privilege(r, 'public.'||t, 'INSERT')
         OR has_table_privilege(r, 'public.'||t, 'UPDATE') OR has_table_privilege(r, 'public.'||t, 'DELETE')
         OR has_table_privilege(r, 'public.'||t, 'TRUNCATE') THEN
        RAISE EXCEPTION 'Client role % has privileges on %', r, t;
      END IF;
    END LOOP;
    IF has_table_privilege('service_role', 'public.'||t, 'DELETE')
       OR has_table_privilege('service_role', 'public.'||t, 'TRUNCATE') THEN
      RAISE EXCEPTION 'service_role can delete from %', t;
    END IF;
  END LOOP;
  IF has_table_privilege('service_role','public.inventory_lot_movements','UPDATE') THEN
    RAISE EXCEPTION 'Lot ledger must be append-only for service_role';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_constraint
      WHERE conrelid='public.inventory_lot_movements'::regclass
        AND confrelid='public.companies'::regclass AND confdeltype='r') THEN
    RAISE EXCEPTION 'Lot ledger company FK must be RESTRICT';
  END IF;
END;
$shape$;

INSERT INTO public.companies (id, name) VALUES ('11111111-1111-4111-8111-111111117101', 'ci-lot-ledger');
SET LOCAL ROLE service_role;
INSERT INTO public.inventory_lot_movements
  (company_id, movement_type, sku, lot_code, quantity_cases, occurred_on, supplier_name,
   receipt_ref, source_system, idempotency_key)
VALUES ('11111111-1111-4111-8111-111111117101','receipt','RIOJA-12','L2026A',120.5,'2026-12-01',
        'Bodega Test','RCV-1','wms','ci-lot-1');
-- Duplicate delivery is rejected by the idempotency key.
DO $dup$
BEGIN
  BEGIN
    INSERT INTO public.inventory_lot_movements
      (company_id, movement_type, sku, lot_code, quantity_cases, occurred_on, supplier_name,
       receipt_ref, source_system, idempotency_key)
    VALUES ('11111111-1111-4111-8111-111111117101','receipt','RIOJA-12','L2026A',1,'2026-12-01',
            'Bodega Test','RCV-1','wms','ci-lot-1');
    RAISE EXCEPTION 'duplicate idempotency key accepted';
  EXCEPTION WHEN unique_violation THEN NULL;
  END;
  BEGIN
    INSERT INTO public.inventory_lot_movements
      (company_id, movement_type, sku, lot_code, quantity_cases, occurred_on, source_system, idempotency_key)
    VALUES ('11111111-1111-4111-8111-111111117101','sale_allocation','RIOJA-12','L2026A',1,'2026-12-02','erp','ci-lot-2');
    RAISE EXCEPTION 'sale without customer/invoice accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  BEGIN
    UPDATE public.inventory_lot_movements SET quantity_cases=1 WHERE idempotency_key='ci-lot-1';
    RAISE EXCEPTION 'service_role updated the lot ledger';
  EXCEPTION WHEN insufficient_privilege THEN NULL;
  END;
END;
$dup$;
RESET ROLE;

DO $owner$
BEGIN
  IF (SELECT quantity_cases FROM public.inventory_lot_movements WHERE idempotency_key='ci-lot-1') <> 120.5 THEN
    RAISE EXCEPTION 'quantity not stored exactly';
  END IF;
  BEGIN
    DELETE FROM public.inventory_lot_movements WHERE idempotency_key='ci-lot-1';
    RAISE EXCEPTION 'owner deleted a lot movement';
  EXCEPTION WHEN raise_exception THEN
    IF SQLERRM NOT LIKE '%append-only%' THEN RAISE; END IF;
  END;
  BEGIN
    DELETE FROM public.companies WHERE id='11111111-1111-4111-8111-111111117101';
    RAISE EXCEPTION 'company with lot history was deleted';
  EXCEPTION WHEN foreign_key_violation THEN NULL;
  END;
END;
$owner$;

-- Outbound movements can never oversell a lot (single row, multi-row
-- statement), and a retried already-committed movement is ignored, not
-- rejected against its own balance.
SET LOCAL ROLE service_role;
INSERT INTO public.inventory_lot_movements
  (company_id, movement_type, sku, lot_code, quantity_cases, occurred_on, customer_id, invoice_ref,
   source_system, idempotency_key)
VALUES ('11111111-1111-4111-8111-111111117101','sale_allocation','rioja-12','l2026a',100.5,'2026-12-02',
        'cust-1','INV-1','erp','ci-sale-1');
INSERT INTO public.inventory_lot_movements
  (company_id, movement_type, sku, lot_code, quantity_cases, occurred_on, customer_id, invoice_ref,
   source_system, idempotency_key)
VALUES ('11111111-1111-4111-8111-111111117101','sale_allocation','RIOJA-12','L2026A',100.5,'2026-12-02',
        'cust-1','INV-1','erp','ci-sale-1')
ON CONFLICT (company_id, idempotency_key) DO NOTHING;
DO $oversell$
BEGIN
  BEGIN
    INSERT INTO public.inventory_lot_movements
      (company_id, movement_type, sku, lot_code, quantity_cases, occurred_on, customer_id, invoice_ref,
       source_system, idempotency_key)
    VALUES ('11111111-1111-4111-8111-111111117101','sale_allocation','RIOJA-12','L2026A',20.0001,'2026-12-03',
            'cust-2','INV-2','erp','ci-sale-2');
    RAISE EXCEPTION 'oversold a lot with a single row';
  EXCEPTION WHEN check_violation THEN
    IF SQLERRM NOT LIKE 'insufficient lot balance%' THEN RAISE; END IF;
  END;
  BEGIN
    INSERT INTO public.inventory_lot_movements
      (company_id, movement_type, sku, lot_code, quantity_cases, occurred_on, customer_id, invoice_ref,
       source_system, idempotency_key)
    VALUES ('11111111-1111-4111-8111-111111117101','sale_allocation','RIOJA-12','L2026A',15,'2026-12-03',
            'cust-2','INV-2','erp','ci-sale-3'),
           ('11111111-1111-4111-8111-111111117101','adjustment_out','RIOJA-12','L2026A',15,'2026-12-03',
            '','','erp','ci-adj-1');
    RAISE EXCEPTION 'oversold a lot within one statement';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
END;
$oversell$;
-- Exactly the remaining 20 cases can still be sold.
INSERT INTO public.inventory_lot_movements
  (company_id, movement_type, sku, lot_code, quantity_cases, occurred_on, customer_id, invoice_ref,
   source_system, idempotency_key)
VALUES ('11111111-1111-4111-8111-111111117101','sale_allocation','RIOJA-12','L2026A',20,'2026-12-03',
        'cust-2','INV-2','erp','ci-sale-4');
RESET ROLE;
DO $balance$
BEGIN
  IF (SELECT sum(CASE WHEN movement_type IN ('receipt','customer_return') THEN quantity_cases
                      ELSE -quantity_cases END)
        FROM public.inventory_lot_movements
       WHERE company_id='11111111-1111-4111-8111-111111117101') <> 0 THEN
    RAISE EXCEPTION 'lot balance is not exactly zero';
  END IF;
  IF (SELECT count(*) FROM public.inventory_lot_movements WHERE idempotency_key='ci-sale-1') <> 1 THEN
    RAISE EXCEPTION 'retried sale was duplicated';
  END IF;
END;
$balance$;

ROLLBACK;
SELECT 'PASS import_inventory_traceability_schema' AS result;
