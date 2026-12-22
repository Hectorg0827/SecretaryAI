-- Disposable PostgreSQL checks for owner_goals / watch_items / research_findings.
DO $t$
DECLARE tbl text;
BEGIN
  FOREACH tbl IN ARRAY ARRAY['owner_goals','watch_items','research_findings'] LOOP
    IF NOT (SELECT relrowsecurity FROM pg_class WHERE oid = ('public.' || tbl)::regclass) THEN
      RAISE EXCEPTION 'RLS must be enabled on %', tbl;
    END IF;
    IF has_table_privilege('anon', 'public.' || tbl, 'SELECT')
       OR has_table_privilege('authenticated', 'public.' || tbl, 'SELECT')
       OR has_table_privilege('authenticated', 'public.' || tbl, 'INSERT')
       OR has_table_privilege('authenticated', 'public.' || tbl, 'TRUNCATE') THEN
      RAISE EXCEPTION 'Browser roles must not access %', tbl;
    END IF;
    IF has_table_privilege('service_role', 'public.' || tbl, 'DELETE')
       OR has_table_privilege('service_role', 'public.' || tbl, 'TRUNCATE') THEN
      RAISE EXCEPTION 'service_role must not delete or truncate %', tbl;
    END IF;
    IF NOT has_table_privilege('service_role', 'public.' || tbl, 'SELECT')
       OR NOT has_table_privilege('service_role', 'public.' || tbl, 'INSERT')
       OR NOT has_table_privilege('service_role', 'public.' || tbl, 'UPDATE') THEN
      RAISE EXCEPTION 'service_role needs select/insert/update on %', tbl;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_policies WHERE tablename = tbl
                   AND qual LIKE '%company_id%') THEN
      RAISE EXCEPTION 'company_id isolation policy missing on %', tbl;
    END IF;
  END LOOP;
END $t$;

BEGIN;
INSERT INTO companies(id, name) VALUES
  ('99999999-9999-4999-8999-999999999981', '__goal_test_a'),
  ('99999999-9999-4999-8999-999999999982', '__goal_test_b');
INSERT INTO owner_goals(id, company_id, title, goal_type, metric, target_value, brands, states)
  VALUES ('99999999-9999-4999-8999-9999999999a1', '99999999-9999-4999-8999-999999999981',
          'Sell 50k of Cañita in NJ', 'sales_target', 'net_sales', 50000, '{Cañita}', '{NJ}');
INSERT INTO watch_items(id, company_id, topic, region)
  VALUES ('99999999-9999-4999-8999-9999999999b1', '99999999-9999-4999-8999-999999999981',
          'RTD rules', 'NJ');
DO $c$
BEGIN
  BEGIN  -- an active goal must carry a confirmation time
    INSERT INTO owner_goals(company_id, title, status)
      VALUES ('99999999-9999-4999-8999-999999999981', 'x', 'active');
    RAISE EXCEPTION 'active goal without confirmation accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  BEGIN  -- target value needs a metric
    INSERT INTO owner_goals(company_id, title, target_value)
      VALUES ('99999999-9999-4999-8999-999999999981', 'x', 10);
    RAISE EXCEPTION 'target without metric accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  BEGIN  -- a finding cannot point at another company's watch item
    INSERT INTO research_findings(company_id, watch_item_id, source_adapter, source_url, title, fingerprint)
      VALUES ('99999999-9999-4999-8999-999999999982', '99999999-9999-4999-8999-9999999999b1',
              'rss', 'https://example.gov/a', 't', repeat('a', 64));
    RAISE EXCEPTION 'cross-tenant finding accepted';
  EXCEPTION WHEN foreign_key_violation THEN NULL;
  END;
  BEGIN  -- confirmed needs a named reviewer
    INSERT INTO research_findings(company_id, watch_item_id, source_adapter, source_url, title,
                                  fingerprint, verification_status)
      VALUES ('99999999-9999-4999-8999-999999999981', '99999999-9999-4999-8999-9999999999b1',
              'rss', 'https://example.gov/a', 't', repeat('b', 64), 'confirmed');
    RAISE EXCEPTION 'confirmed finding without reviewer accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
  BEGIN  -- non-http source URL
    INSERT INTO research_findings(company_id, watch_item_id, source_adapter, source_url, title, fingerprint)
      VALUES ('99999999-9999-4999-8999-999999999981', '99999999-9999-4999-8999-9999999999b1',
              'rss', 'javascript:alert(1)', 't', repeat('c', 64));
    RAISE EXCEPTION 'non-http source url accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
END $c$;
INSERT INTO research_findings(company_id, watch_item_id, source_adapter, source_url, title, fingerprint)
  VALUES ('99999999-9999-4999-8999-999999999981', '99999999-9999-4999-8999-9999999999b1',
          'rss', 'https://example.gov/a', 'New RTD rule', repeat('d', 64));
-- An unconfirmed proposal (goal or watch item) can be discarded by archiving it.
INSERT INTO owner_goals(id, company_id, title)
  VALUES ('99999999-9999-4999-8999-9999999999a2', '99999999-9999-4999-8999-999999999981', 'Proposed by chat');
UPDATE owner_goals SET status = 'archived' WHERE id = '99999999-9999-4999-8999-9999999999a2';
INSERT INTO watch_items(id, company_id, topic)
  VALUES ('99999999-9999-4999-8999-9999999999b2', '99999999-9999-4999-8999-999999999981', 'Proposed watch');
UPDATE watch_items SET status = 'archived' WHERE id = '99999999-9999-4999-8999-9999999999b2';
DO $a$
BEGIN
  BEGIN  -- but a paused watch item still needs a confirmation
    UPDATE watch_items SET status = 'paused' WHERE id = '99999999-9999-4999-8999-9999999999b2';
    RAISE EXCEPTION 'unconfirmed paused watch item accepted';
  EXCEPTION WHEN check_violation THEN NULL;
  END;
END $a$;
DO $s$
BEGIN
  IF (SELECT verification_status FROM research_findings WHERE fingerprint = repeat('d', 64)) <> 'unverified' THEN
    RAISE EXCEPTION 'findings must default to unverified';
  END IF;
END $s$;
ROLLBACK;
