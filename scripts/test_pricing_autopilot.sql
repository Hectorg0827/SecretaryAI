-- Disposable PostgreSQL checks for 20261224100000_pricing_autopilot.sql. Rolled back.
BEGIN;
INSERT INTO companies(id,name) VALUES
 ('77777777-7777-4777-8777-777777777701','__pa_a'),('77777777-7777-4777-8777-777777777702','__pa_b');
INSERT INTO users(id,company_id,email,full_name,role,is_active,hashed_password) VALUES
 ('77777777-7777-4777-8777-777777777711','77777777-7777-4777-8777-777777777701','pa1@example.invalid','P One','owner',true,'x'),
 ('77777777-7777-4777-8777-777777777712','77777777-7777-4777-8777-777777777701','pa2@example.invalid','P Two','manager',true,'x'),
 ('77777777-7777-4777-8777-777777777713','77777777-7777-4777-8777-777777777701','pa3@example.invalid','P Three','sales_rep',true,'x'),
 ('77777777-7777-4777-8777-777777777721','77777777-7777-4777-8777-777777777702','pb1@example.invalid','B One','owner',true,'x');
INSERT INTO regulatory_rate_changes(id,company_id,rule_key,jurisdiction_code,title,old_value,new_value,value_unit,effective_on,source_url,found_by)
VALUES ('77777777-7777-4777-8777-777777777731','77777777-7777-4777-8777-777777777701','duty.additional.do','US','Tariff DR',12.5,17.5,'percent_of_value','2027-02-01','https://ustr.gov/x','person');
INSERT INTO price_change_proposals(id,company_id,rate_change_id,sku,package_label,market_code,channel,current_price,current_cost,new_cost,cost_lines,proposed_price,effective_from,proposed_by)
VALUES ('77777777-7777-4777-8777-777777777741','77777777-7777-4777-8777-777777777701','77777777-7777-4777-8777-777777777731','RUM','12x750ml','NY','retail',100,60,63,'[{"component":"product","amount":"50"},{"component":"duty","amount":"13"}]',105,'2027-02-01','77777777-7777-4777-8777-777777777711');

CREATE FUNCTION pg_temp.expect_error(p_sql text, p_label text) RETURNS void LANGUAGE plpgsql AS $f$
BEGIN
  BEGIN EXECUTE p_sql; EXCEPTION WHEN OTHERS THEN RETURN; END;
  RAISE EXCEPTION 'expected failure: %', p_label;
END $f$;

SELECT pg_temp.expect_error($$SELECT approve_price_change('77777777-7777-4777-8777-777777777701','77777777-7777-4777-8777-777777777741','77777777-7777-4777-8777-777777777712',105)$$,'unconfirmed rate change');
UPDATE regulatory_rate_changes SET status='confirmed',confirmed_by='77777777-7777-4777-8777-777777777711',confirmed_at=now();
SELECT pg_temp.expect_error($$SELECT approve_price_change('77777777-7777-4777-8777-777777777701','77777777-7777-4777-8777-777777777741','77777777-7777-4777-8777-777777777711',105)$$,'same person');
SELECT pg_temp.expect_error($$SELECT approve_price_change('77777777-7777-4777-8777-777777777701','77777777-7777-4777-8777-777777777741','77777777-7777-4777-8777-777777777713',105)$$,'sales rep');
SELECT pg_temp.expect_error($$SELECT approve_price_change('77777777-7777-4777-8777-777777777702','77777777-7777-4777-8777-777777777741','77777777-7777-4777-8777-777777777721',105)$$,'other company');
SELECT pg_temp.expect_error($$SELECT approve_price_change('77777777-7777-4777-8777-777777777701','77777777-7777-4777-8777-777777777741','77777777-7777-4777-8777-777777777712',0)$$,'zero price');
SELECT approve_price_change('77777777-7777-4777-8777-777777777701','77777777-7777-4777-8777-777777777741','77777777-7777-4777-8777-777777777712',105);
SELECT pg_temp.expect_error($$SELECT approve_price_change('77777777-7777-4777-8777-777777777701','77777777-7777-4777-8777-777777777741','77777777-7777-4777-8777-777777777712',105)$$,'second approval');

-- A later price ends the earlier one the day before; history is kept.
INSERT INTO price_change_proposals(id,company_id,sku,package_label,market_code,channel,current_price,current_cost,new_cost,cost_lines,proposed_price,effective_from,proposed_by)
VALUES ('77777777-7777-4777-8777-777777777742','77777777-7777-4777-8777-777777777701','RUM','12x750ml','NY','retail',105,63,64,'[{"component":"product","amount":"64"}]',107,'2027-04-01','77777777-7777-4777-8777-777777777711');
SELECT approve_price_change('77777777-7777-4777-8777-777777777701','77777777-7777-4777-8777-777777777742','77777777-7777-4777-8777-777777777712',107);
DO $c$
BEGIN
  IF (SELECT count(*) FROM pricing_price_book WHERE sku='RUM' AND status='approved') <> 2
     OR (SELECT effective_to FROM pricing_price_book WHERE sku='RUM' AND list_price_per_case=105) <> DATE '2027-03-31'
     OR (SELECT count(*) FROM pricing_cost_lines l JOIN pricing_cost_snapshots s ON s.id=l.cost_snapshot_id WHERE s.sku='RUM') <> 3
     OR (SELECT count(*) FROM audit_events WHERE event_type='price_change_approved') <> 2 THEN
    RAISE EXCEPTION 'approved price history is wrong';
  END IF;
END $c$;
-- A price approved afterwards for an earlier month leaves the later one in place.
INSERT INTO price_change_proposals(id,company_id,sku,package_label,market_code,channel,current_price,current_cost,new_cost,cost_lines,proposed_price,effective_from,proposed_by)
VALUES ('77777777-7777-4777-8777-777777777743','77777777-7777-4777-8777-777777777701','RUM','12x750ml','NY','retail',105,63,64,'[{"component":"product","amount":"64"}]',106,'2027-03-01','77777777-7777-4777-8777-777777777711');
SELECT approve_price_change('77777777-7777-4777-8777-777777777701','77777777-7777-4777-8777-777777777743','77777777-7777-4777-8777-777777777712',106);
DO $c$
BEGIN
  IF (SELECT status FROM pricing_price_book WHERE sku='RUM' AND list_price_per_case=107) <> 'approved'
     OR (SELECT effective_to FROM pricing_price_book WHERE sku='RUM' AND list_price_per_case=106) <> DATE '2027-03-31'
     OR (SELECT effective_to FROM pricing_price_book WHERE sku='RUM' AND list_price_per_case=105) <> DATE '2027-02-28' THEN
    RAISE EXCEPTION 'a later approved price was lost or overlaps';
  END IF;
END $c$;
DO $g$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['pricing_product_cards','pricing_desk_settings','regulatory_reviews','regulatory_rate_changes',
                           'regulatory_department_steps','price_change_proposals','published_price_checks'] LOOP
    IF NOT (SELECT relrowsecurity FROM pg_class WHERE oid=('public.'||t)::regclass) THEN RAISE EXCEPTION 'RLS off: %', t; END IF;
    IF has_table_privilege('anon','public.'||t,'SELECT') OR has_table_privilege('authenticated','public.'||t,'SELECT')
       OR has_table_privilege('service_role','public.'||t,'DELETE') OR has_table_privilege('service_role','public.'||t,'TRUNCATE') THEN
      RAISE EXCEPTION 'unsafe grant: %', t; END IF;
  END LOOP;
  IF has_table_privilege('service_role','public.published_price_checks','UPDATE') THEN RAISE EXCEPTION 'price checks must be append-only'; END IF;
  IF has_table_privilege('service_role','public.pricing_price_book','INSERT') OR has_table_privilege('service_role','public.pricing_price_book','UPDATE') THEN
    RAISE EXCEPTION 'price book may only be written by approve_price_change'; END IF;
  IF has_function_privilege('authenticated','public.approve_price_change(uuid,uuid,uuid,numeric)','EXECUTE') THEN RAISE EXCEPTION 'approval function exposed'; END IF;
END $g$;
ROLLBACK;
