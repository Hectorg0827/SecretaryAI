-- Disposable PostgreSQL checks for 20261224110000_supplier_bill_backs.sql. Rolled back.
BEGIN;
INSERT INTO companies(id,name) VALUES
 ('88888888-8888-4888-8888-888888888801','__bb_a'),('88888888-8888-4888-8888-888888888802','__bb_b');
INSERT INTO users(id,company_id,email,full_name,role,is_active,hashed_password) VALUES
 ('88888888-8888-4888-8888-888888888811','88888888-8888-4888-8888-888888888801','bb1@example.invalid','One','owner',true,'x'),
 ('88888888-8888-4888-8888-888888888821','88888888-8888-4888-8888-888888888802','bb2@example.invalid','Two','owner',true,'x');
INSERT INTO brand_promotions(id,company_id,name,brand,kind,start_date,end_date)
 VALUES ('88888888-8888-4888-8888-888888888831','88888888-8888-4888-8888-888888888801','DA','V','depletion_allowance','2026-10-01','2026-10-31');
CREATE FUNCTION pg_temp.expect_error(p_sql text, p_label text) RETURNS void LANGUAGE plpgsql AS $f$
BEGIN
  BEGIN EXECUTE p_sql; EXCEPTION WHEN OTHERS THEN RETURN; END;
  RAISE EXCEPTION 'expected failure: %', p_label;
END $f$;
INSERT INTO supplier_arrangements(company_id,supplier_ref,settlement_method) VALUES ('88888888-8888-4888-8888-888888888801','Bodega','credit');
SELECT pg_temp.expect_error($$INSERT INTO supplier_arrangements(company_id,supplier_ref) VALUES ('88888888-8888-4888-8888-888888888801','BODEGA')$$,'same supplier twice');
SELECT pg_temp.expect_error($$INSERT INTO supplier_arrangements(company_id,supplier_ref,settlement_method) VALUES ('88888888-8888-4888-8888-888888888801','X','cash')$$,'unknown method');
SELECT pg_temp.expect_error($$INSERT INTO supplier_arrangements(company_id,supplier_ref,pays_basis,pays_rate) VALUES ('88888888-8888-4888-8888-888888888801','X','promotion_share',101)$$,'share over 100');
INSERT INTO bill_back_claims(id,company_id,claim_number,supplier_ref,promotion_id,title,period_start,period_end,settlement_method,terms,evidence,cases,claimed_amount)
 VALUES ('88888888-8888-4888-8888-888888888841','88888888-8888-4888-8888-888888888801','BB-0000000A','Bodega','88888888-8888-4888-8888-888888888831','DA','2026-10-01','2026-10-31','credit','{}','[]',40,100);
SELECT pg_temp.expect_error($$INSERT INTO bill_back_claims(company_id,claim_number,supplier_ref,promotion_id,title,period_start,period_end,settlement_method,terms,evidence,cases,claimed_amount)
 VALUES ('88888888-8888-4888-8888-888888888801','BB-0000000B','Bodega','88888888-8888-4888-8888-888888888831','DA','2026-10-01','2026-10-31','credit','{}','[]',40,100)$$,'promotion billed twice');
SELECT pg_temp.expect_error($$INSERT INTO bill_back_claims(company_id,claim_number,supplier_ref,promotion_id,title,period_start,period_end,settlement_method,terms,evidence,cases,claimed_amount)
 VALUES ('88888888-8888-4888-8888-888888888802','BB-0000000C','Bodega','88888888-8888-4888-8888-888888888831','DA','2026-10-01','2026-10-31','credit','{}','[]',40,100)$$,'promotion of another company');
SELECT pg_temp.expect_error($$SELECT settle_bill_back_claim('88888888-8888-4888-8888-888888888801','88888888-8888-4888-8888-888888888841','88888888-8888-4888-8888-888888888811','credit',50,'CM1','2026-12-01',false)$$,'settling a draft');
UPDATE bill_back_claims SET status='sent',sent_on='2026-11-05' WHERE claim_number='BB-0000000A';
SELECT pg_temp.expect_error($$SELECT settle_bill_back_claim('88888888-8888-4888-8888-888888888802','88888888-8888-4888-8888-888888888841','88888888-8888-4888-8888-888888888821','credit',50,'CM1','2026-12-01',false)$$,'other company');
SELECT pg_temp.expect_error($$SELECT settle_bill_back_claim('88888888-8888-4888-8888-888888888801','88888888-8888-4888-8888-888888888841','88888888-8888-4888-8888-888888888821','credit',50,'CM1','2026-12-01',false)$$,'actor of another company');
SELECT pg_temp.expect_error($$SELECT settle_bill_back_claim('88888888-8888-4888-8888-888888888801','88888888-8888-4888-8888-888888888841','88888888-8888-4888-8888-888888888811','credit',50.005,'CM1','2026-12-01',false)$$,'fraction of a cent');
SELECT settle_bill_back_claim('88888888-8888-4888-8888-888888888801','88888888-8888-4888-8888-888888888841','88888888-8888-4888-8888-888888888811','credit',50,'CM1','2026-12-01',false);
SELECT pg_temp.expect_error($$SELECT settle_bill_back_claim('88888888-8888-4888-8888-888888888801','88888888-8888-4888-8888-888888888841','88888888-8888-4888-8888-888888888811','credit',50,' cm1 ','2026-12-01',false)$$,'same credit twice');
SELECT pg_temp.expect_error($$SELECT settle_bill_back_claim('88888888-8888-4888-8888-888888888801','88888888-8888-4888-8888-888888888841','88888888-8888-4888-8888-888888888811','credit',50.01,'CM2','2026-12-01',false)$$,'more than claimed');
DO $c$ BEGIN
  IF (SELECT status||received_amount::text FROM bill_back_claims WHERE claim_number='BB-0000000A') <> 'part_paid50.00' THEN RAISE EXCEPTION 'part payment wrong'; END IF;
END $c$;
SELECT settle_bill_back_claim('88888888-8888-4888-8888-888888888801','88888888-8888-4888-8888-888888888841','88888888-8888-4888-8888-888888888811','check',50,'1001','2026-12-02',false);
DO $c$
DECLARE t text;
BEGIN
  IF (SELECT status FROM bill_back_claims WHERE claim_number='BB-0000000A') <> 'paid' THEN RAISE EXCEPTION 'full payment wrong'; END IF;
  IF (SELECT count(*) FROM audit_events WHERE event_type='bill_back_settled' AND company_id='88888888-8888-4888-8888-888888888801') <> 2 THEN RAISE EXCEPTION 'audit missing'; END IF;
  FOREACH t IN ARRAY ARRAY['supplier_arrangements','bill_back_claims','bill_back_settlements'] LOOP
    IF NOT (SELECT relrowsecurity FROM pg_class WHERE oid=('public.'||t)::regclass) THEN RAISE EXCEPTION 'RLS off on %',t; END IF;
    IF has_table_privilege('authenticated','public.'||t,'SELECT') OR has_table_privilege('anon','public.'||t,'SELECT')
       OR has_table_privilege('service_role','public.'||t,'DELETE') OR has_table_privilege('service_role','public.'||t,'TRUNCATE') THEN
      RAISE EXCEPTION 'grants too wide on %',t; END IF;
  END LOOP;
  IF has_column_privilege('service_role','public.bill_back_claims','claimed_amount','UPDATE')
     OR has_column_privilege('service_role','public.bill_back_claims','received_amount','UPDATE')
     OR has_table_privilege('service_role','public.bill_back_settlements','INSERT') THEN RAISE EXCEPTION 'claim money is writable outside its function'; END IF;
END $c$;
-- One $80 credit across two claims: the second can only take what is left.
INSERT INTO bill_back_claims(id,company_id,claim_number,supplier_ref,title,period_start,period_end,settlement_method,terms,evidence,cases,claimed_amount,status,sent_on)
 SELECT ('88888888-8888-4888-8888-88888888885'||n)::uuid,'88888888-8888-4888-8888-888888888801','BB-000000F'||n,'Bodega','P'||n,'2026-10-01','2026-10-31','credit','{}','[]',40,100,'sent','2026-11-05' FROM generate_series(1,2) n;
SELECT pg_temp.expect_error($$SELECT settle_bill_back_claim('88888888-8888-4888-8888-888888888801','88888888-8888-4888-8888-888888888851','88888888-8888-4888-8888-888888888811','credit',100,'CM8','2026-12-01',false,'VC8',80)$$,'more than the credit');
SELECT pg_temp.expect_error($$SELECT settle_bill_back_claim('88888888-8888-4888-8888-888888888801','88888888-8888-4888-8888-888888888851','88888888-8888-4888-8888-888888888811','credit',10,'CM8','2026-12-01',false,'VC8')$$,'credit of unknown value');
SELECT settle_bill_back_claim('88888888-8888-4888-8888-888888888801','88888888-8888-4888-8888-888888888851','88888888-8888-4888-8888-888888888811','credit',50,'CM8','2026-12-01',false,'VC8',80);
SELECT pg_temp.expect_error($$SELECT settle_bill_back_claim('88888888-8888-4888-8888-888888888801','88888888-8888-4888-8888-888888888852','88888888-8888-4888-8888-888888888811','credit',50,'CM8','2026-12-01',false,'VC8',80)$$,'credit used twice');
SELECT settle_bill_back_claim('88888888-8888-4888-8888-888888888801','88888888-8888-4888-8888-888888888852','88888888-8888-4888-8888-888888888811','credit',30,'CM8','2026-12-01',false,'VC8',80);
ROLLBACK;
