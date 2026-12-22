-- Disposable PostgreSQL checks for 20261222170000_sales_order_channel.sql.
-- Run ONLY against a throwaway database (never staging/production), after
-- 20261221080000_sales_ops.sql and the channel migration have been applied.
-- Everything it writes is rolled back.
\set ON_ERROR_STOP 1

DO $t$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = 'public'
                 AND table_name = 'order_queue' AND column_name = 'channel'
                 AND data_type = 'text' AND is_nullable = 'YES') THEN
    RAISE EXCEPTION 'order_queue.channel must be a nullable text column';
  END IF;
  IF (SELECT count(*) FROM pg_constraint WHERE conname = 'ck_order_queue_channel'
      AND conrelid = 'public.order_queue'::regclass) <> 1 THEN
    RAISE EXCEPTION 'exactly one ck_order_queue_channel constraint expected';
  END IF;
  IF NOT (SELECT relrowsecurity FROM pg_class WHERE oid = 'public.order_queue'::regclass) THEN
    RAISE EXCEPTION 'RLS must stay enabled on order_queue';
  END IF;
  IF has_table_privilege('anon', 'public.order_queue', 'SELECT')
     OR has_table_privilege('authenticated', 'public.order_queue', 'SELECT')
     OR has_table_privilege('authenticated', 'public.order_queue', 'TRUNCATE')
     OR has_column_privilege('authenticated', 'public.order_queue', 'channel', 'UPDATE') THEN
    RAISE EXCEPTION 'browser roles must not read or write order_queue';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE schemaname = 'public' AND tablename = 'order_queue'
                 AND policyname = 'company_isolation' AND qual LIKE '%company_id%') THEN
    RAISE EXCEPTION 'company_id isolation policy missing on order_queue';
  END IF;
END $t$;

BEGIN;
INSERT INTO companies(id, name) VALUES ('99999999-9999-4999-8999-99999999c0a1', '__channel_test_a');
INSERT INTO order_queue(company_id, source, source_ref)
  VALUES ('99999999-9999-4999-8999-99999999c0a1', 'manual', 'legacy-no-channel');
INSERT INTO order_queue(company_id, source, source_ref, channel)
  VALUES ('99999999-9999-4999-8999-99999999c0a1', 'manual', 'on-prem', 'on_premise');
DO $c$
BEGIN
  IF (SELECT channel FROM order_queue WHERE source_ref = 'legacy-no-channel') IS NOT NULL THEN
    RAISE EXCEPTION 'an order without a channel must stay NULL (unassigned)';
  END IF;
  BEGIN
    INSERT INTO order_queue(company_id, source, source_ref, channel)
      VALUES ('99999999-9999-4999-8999-99999999c0a1', 'manual', 'bad', 'wholesale_club');
    RAISE EXCEPTION 'unknown channel accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  BEGIN
    UPDATE order_queue SET channel = 'On-Premise' WHERE source_ref = 'on-prem';
    RAISE EXCEPTION 'mis-cased channel accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
END $c$;
ROLLBACK;
