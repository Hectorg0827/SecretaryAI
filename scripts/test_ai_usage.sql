-- Disposable PostgreSQL checks for 20261224120000_ai_usage.sql. Rolled back.
BEGIN;
INSERT INTO companies(id,name) VALUES
 ('77777777-7777-4777-8777-777777777701','__ai_a'),('77777777-7777-4777-8777-777777777702','__ai_b');
INSERT INTO users(id,company_id,email,full_name,role,is_active,hashed_password) VALUES
 ('77777777-7777-4777-8777-777777777711','77777777-7777-4777-8777-777777777701','ai1@example.invalid','One','owner',true,'x'),
 ('77777777-7777-4777-8777-777777777721','77777777-7777-4777-8777-777777777702','ai2@example.invalid','Two','owner',true,'x');
INSERT INTO ai_spending_limits(company_id,monthly_limit_usd) VALUES ('77777777-7777-4777-8777-777777777701',12.50);
-- Last month must not count towards this month.
INSERT INTO ai_usage_monthly VALUES ('77777777-7777-4777-8777-777777777701',
  (date_trunc('month', now() AT TIME ZONE 'UTC') - interval '1 month')::date,'chat','m',9,900);
SET LOCAL ROLE service_role;
SELECT record_ai_usage('77777777-7777-4777-8777-777777777701','77777777-7777-4777-8777-777777777711','chat','anthropic','m',10,5,0,0,100);
SELECT record_ai_usage('77777777-7777-4777-8777-777777777701','77777777-7777-4777-8777-777777777711','chat','anthropic','m',10,5,0,0,23);
SELECT record_ai_usage('77777777-7777-4777-8777-777777777701',NULL,'classify_intent','anthropic','h',10,5,0,0,7);
SELECT record_ai_usage('77777777-7777-4777-8777-777777777702','77777777-7777-4777-8777-777777777711','chat','anthropic','m',10,5,0,0,5000);
DO $c$
DECLARE a jsonb := get_ai_spend('77777777-7777-4777-8777-777777777701'); b jsonb := get_ai_spend('77777777-7777-4777-8777-777777777702');
BEGIN
  IF a->>'spent_micro_usd' <> '130' OR a->>'monthly_limit_usd' <> '12.50' THEN RAISE EXCEPTION 'wrong spend: %', a; END IF;
  IF b->>'spent_micro_usd' <> '5000' OR b->>'monthly_limit_usd' IS NOT NULL THEN RAISE EXCEPTION 'companies mixed: %', b; END IF;
  IF (SELECT calls FROM ai_usage_monthly WHERE company_id='77777777-7777-4777-8777-777777777701' AND task='chat'
      AND month = date_trunc('month', now() AT TIME ZONE 'UTC')::date) <> 2 THEN RAISE EXCEPTION 'calls not counted'; END IF;
  -- Only this person's own calls; the other company cannot add to their meter.
  IF (SELECT string_agg(company_id::text||calls||':'||cost_micro_usd, ',') FROM ai_usage_user_monthly)
     <> '77777777-7777-4777-8777-7777777777012:123' THEN RAISE EXCEPTION 'personal meter wrong'; END IF;
  BEGIN
    PERFORM record_ai_usage('77777777-7777-4777-8777-777777777701',NULL,'chat','anthropic','m',10,5,0,0,-1);
    RAISE EXCEPTION 'negative cost accepted' USING ERRCODE='P0099';
  EXCEPTION WHEN check_violation THEN NULL; END;
END $c$;
RESET ROLE;
DO $c$
DECLARE t text; r text;
BEGIN
  FOREACH t IN ARRAY ARRAY['ai_usage_events','ai_usage_monthly','ai_usage_user_monthly','ai_spending_limits'] LOOP
    IF NOT (SELECT relrowsecurity FROM pg_class WHERE oid=('public.'||t)::regclass) THEN RAISE EXCEPTION 'RLS off on %',t; END IF;
    IF has_table_privilege('service_role','public.'||t,'INSERT,UPDATE,DELETE,TRUNCATE') THEN RAISE EXCEPTION 'server can rewrite %',t; END IF;
    FOREACH r IN ARRAY ARRAY['anon','authenticated'] LOOP
      IF has_table_privilege(r,'public.'||t,'SELECT,INSERT,UPDATE,DELETE,TRUNCATE') THEN RAISE EXCEPTION '% can reach %',r,t; END IF;
    END LOOP;
  END LOOP;
  FOREACH r IN ARRAY ARRAY['anon','authenticated'] LOOP
    IF has_function_privilege(r,'public.get_ai_spend(uuid)','EXECUTE')
       OR has_function_privilege(r,'public.record_ai_usage(uuid,uuid,text,text,text,bigint,bigint,bigint,bigint,bigint)','EXECUTE') THEN
      RAISE EXCEPTION '% can call AI usage functions',r; END IF;
  END LOOP;
END $c$;
ROLLBACK;
