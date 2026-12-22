-- Disposable PostgreSQL acceptance test for
-- backend/supabase/migrations/20261221120000_automation_kill_switch.sql and
-- backend/supabase/migrations/20261221120100_tamper_evident_action_log.sql.
-- Runs after database/schema.sql (companies, users, action_log) in
-- scripts/validate_schema.sh. Never run against a shared or live database.
\set ON_ERROR_STOP on

BEGIN;

INSERT INTO public.companies (id, name) VALUES
    ('a1a1a1a1-0000-4000-8000-000000000001', '__chain_tenant_a'),
    ('b2b2b2b2-0000-4000-8000-000000000002', '__chain_tenant_b');

-- 1. Inserts build a chain; callers cannot choose the hash fields.
INSERT INTO public.action_log (company_id, actor, action_type, autonomy_level, status, data_involved,
                               chain_seq, prev_hash, row_hash)
VALUES ('a1a1a1a1-0000-4000-8000-000000000001', 'ai', 'send_low_stock_alert', 'notify', 'executed',
        '{"sku": "W-1"}', 999, 'forged', 'forged');
INSERT INTO public.action_log (company_id, actor, action_type, autonomy_level, status, reason)
VALUES ('a1a1a1a1-0000-4000-8000-000000000001', 'owner-1', 'alert_decision', 'control', 'ignored',
        'Not relevant this week');
INSERT INTO public.action_log (company_id, actor, action_type, autonomy_level, status)
VALUES ('b2b2b2b2-0000-4000-8000-000000000002', 'ai', 'run_sync_check', 'autonomous', 'pending');

DO $t$
DECLARE
    v RECORD;
BEGIN
    SELECT count(*) AS n, min(chain_seq) AS lo, max(chain_seq) AS hi
      INTO v FROM public.action_log WHERE company_id = 'a1a1a1a1-0000-4000-8000-000000000001';
    IF v.n <> 2 OR v.lo <> 1 OR v.hi <> 2 THEN
        RAISE EXCEPTION 'chain sequence not assigned by trigger: % % %', v.n, v.lo, v.hi;
    END IF;
    IF EXISTS (SELECT 1 FROM public.action_log WHERE row_hash = 'forged' OR prev_hash = 'forged') THEN
        RAISE EXCEPTION 'caller-supplied hash survived';
    END IF;
    IF (SELECT prev_hash FROM public.action_log
         WHERE company_id = 'a1a1a1a1-0000-4000-8000-000000000001' AND chain_seq = 1) <> repeat('0', 64) THEN
        RAISE EXCEPTION 'genesis link must be 64 zeros';
    END IF;
    IF (SELECT prev_hash FROM public.action_log
         WHERE company_id = 'a1a1a1a1-0000-4000-8000-000000000001' AND chain_seq = 2)
       <> (SELECT row_hash FROM public.action_log
            WHERE company_id = 'a1a1a1a1-0000-4000-8000-000000000001' AND chain_seq = 1) THEN
        RAISE EXCEPTION 'second row does not link to the first';
    END IF;
    IF (SELECT chain_seq FROM public.action_log
         WHERE company_id = 'b2b2b2b2-0000-4000-8000-000000000002') <> 1 THEN
        RAISE EXCEPTION 'chains must be per company';
    END IF;
    SELECT * INTO v FROM public.verify_action_log_chain('a1a1a1a1-0000-4000-8000-000000000001');
    IF NOT v.ok OR v.rows_checked <> 2 THEN
        RAISE EXCEPTION 'intact chain failed verification: %', v.problem;
    END IF;
END
$t$;

-- 2. UPDATE and direct DELETE are refused even for the owner.
DO $t$
BEGIN
    BEGIN
        UPDATE public.action_log SET status = 'approved'
         WHERE company_id = 'a1a1a1a1-0000-4000-8000-000000000001';
        RAISE EXCEPTION 'UPDATE was allowed';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        DELETE FROM public.action_log WHERE company_id = 'a1a1a1a1-0000-4000-8000-000000000001';
        RAISE EXCEPTION 'DELETE was allowed';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END
$t$;

-- 3. Verification detects tampering (simulated by an owner who disables the
--    guard trigger, i.e. someone with full database access).
SAVEPOINT tamper;
ALTER TABLE public.action_log DISABLE TRIGGER action_log_reject_rewrite;
UPDATE public.action_log SET reason = 'rewritten later'
 WHERE company_id = 'a1a1a1a1-0000-4000-8000-000000000001' AND chain_seq = 2;
DO $t$
DECLARE v RECORD;
BEGIN
    SELECT * INTO v FROM public.verify_action_log_chain('a1a1a1a1-0000-4000-8000-000000000001');
    IF v.ok OR v.first_broken_seq <> 2 OR v.problem <> 'row content does not match its hash' THEN
        RAISE EXCEPTION 'content tampering not detected: % % %', v.ok, v.first_broken_seq, v.problem;
    END IF;
END
$t$;
ROLLBACK TO SAVEPOINT tamper;

SAVEPOINT tamper_delete;
ALTER TABLE public.action_log DISABLE TRIGGER action_log_reject_rewrite;
DELETE FROM public.action_log
 WHERE company_id = 'a1a1a1a1-0000-4000-8000-000000000001' AND chain_seq = 1;
DO $t$
DECLARE v RECORD;
BEGIN
    SELECT * INTO v FROM public.verify_action_log_chain('a1a1a1a1-0000-4000-8000-000000000001');
    IF v.ok OR v.first_broken_seq <> 2 THEN
        RAISE EXCEPTION 'deleted row not detected';
    END IF;
END
$t$;
ROLLBACK TO SAVEPOINT tamper_delete;

-- 4. Least privilege on action_log and the kill-switch table.
DO $t$
DECLARE
    v_role TEXT;
BEGIN
    FOREACH v_role IN ARRAY ARRAY['anon', 'authenticated', 'service_role'] LOOP
        IF has_table_privilege(v_role, 'public.action_log', 'UPDATE')
           OR has_table_privilege(v_role, 'public.action_log', 'DELETE')
           OR has_table_privilege(v_role, 'public.action_log', 'TRUNCATE') THEN
            RAISE EXCEPTION '% may rewrite action_log', v_role;
        END IF;
        IF has_table_privilege(v_role, 'public.automation_controls', 'DELETE')
           OR has_table_privilege(v_role, 'public.automation_controls', 'TRUNCATE') THEN
            RAISE EXCEPTION '% may delete kill-switch state', v_role;
        END IF;
    END LOOP;
    IF has_table_privilege('authenticated', 'public.automation_controls', 'UPDATE')
       OR has_table_privilege('authenticated', 'public.automation_controls', 'INSERT') THEN
        RAISE EXCEPTION 'clients may flip the kill switch directly';
    END IF;
    IF has_table_privilege('anon', 'public.automation_controls', 'SELECT') THEN
        RAISE EXCEPTION 'anon may read kill-switch state';
    END IF;
    IF NOT has_table_privilege('service_role', 'public.automation_controls', 'UPDATE') THEN
        RAISE EXCEPTION 'service role must be able to pause/resume';
    END IF;
END
$t$;

-- 5. Tenant isolation through RLS for the kill switch and verification.
INSERT INTO public.automation_controls (company_id, paused, reason)
VALUES ('a1a1a1a1-0000-4000-8000-000000000001', true, 'Owner pressed stop'),
       ('b2b2b2b2-0000-4000-8000-000000000002', false, NULL);
SET LOCAL ROLE authenticated;
SET LOCAL request.jwt.claims = '{"company_id": "a1a1a1a1-0000-4000-8000-000000000001"}';
DO $t$
DECLARE v RECORD;
BEGIN
    IF (SELECT count(*) FROM public.automation_controls) <> 1 THEN
        RAISE EXCEPTION 'kill-switch rows leak across tenants';
    END IF;
    SELECT * INTO v FROM public.verify_action_log_chain('b2b2b2b2-0000-4000-8000-000000000002');
    IF v.rows_checked <> 0 THEN
        RAISE EXCEPTION 'chain verification leaks another tenant';
    END IF;
END
$t$;
RESET ROLE;

-- 6. Erasing a company still cascades through its audit chain.
DELETE FROM public.companies WHERE id = 'b2b2b2b2-0000-4000-8000-000000000002';
DO $t$
BEGIN
    IF EXISTS (SELECT 1 FROM public.action_log WHERE company_id = 'b2b2b2b2-0000-4000-8000-000000000002') THEN
        RAISE EXCEPTION 'company erasure cascade blocked';
    END IF;
END
$t$;

ROLLBACK;
\echo 'tamper-evident action_log and kill-switch checks passed'
