-- Disposable PostgreSQL test: kill-switch change + audit are one transaction.
\set ON_ERROR_STOP on
BEGIN;
INSERT INTO public.companies (id, name) VALUES ('e1e1e1e1-0000-4000-8000-000000000001', '__ks_atomic');
INSERT INTO public.users (id, company_id, email, hashed_password, role)
VALUES ('e2e2e2e2-0000-4000-8000-000000000002', 'e1e1e1e1-0000-4000-8000-000000000001',
        'owner@ks-atomic.test', 'x', 'owner');

-- 1. Pause: state and audit row both land.
SELECT public.change_automation_control('e1e1e1e1-0000-4000-8000-000000000001',
       'e2e2e2e2-0000-4000-8000-000000000002', 'owner', true, NULL, 'stop');
DO $t$
BEGIN
    IF NOT (SELECT paused FROM public.automation_controls
             WHERE company_id = 'e1e1e1e1-0000-4000-8000-000000000001') THEN
        RAISE EXCEPTION 'pause not stored';
    END IF;
    IF (SELECT count(*) FROM public.action_log WHERE company_id = 'e1e1e1e1-0000-4000-8000-000000000001'
          AND action_type = 'automation_paused' AND reason = 'stop') <> 1 THEN
        RAISE EXCEPTION 'pause not audited';
    END IF;
END
$t$;

-- 2. Resume with a failing audit insert: the state must stay paused.
CREATE FUNCTION pg_temp.fail_audit() RETURNS trigger LANGUAGE plpgsql AS
$f$ BEGIN RAISE EXCEPTION 'audit store down'; END $f$;
CREATE TRIGGER zz_fail_audit BEFORE INSERT ON public.action_log
    FOR EACH ROW EXECUTE FUNCTION pg_temp.fail_audit();
DO $t$
BEGIN
    BEGIN
        PERFORM public.change_automation_control('e1e1e1e1-0000-4000-8000-000000000001',
               'e2e2e2e2-0000-4000-8000-000000000002', 'owner', false, NULL, NULL);
        RAISE EXCEPTION 'resume succeeded without audit';
    EXCEPTION WHEN raise_exception THEN
        IF SQLERRM <> 'audit store down' THEN RAISE; END IF;
    END;
    IF NOT (SELECT paused FROM public.automation_controls
             WHERE company_id = 'e1e1e1e1-0000-4000-8000-000000000001') THEN
        RAISE EXCEPTION 'unaudited resume took effect';
    END IF;
END
$t$;
DROP TRIGGER zz_fail_audit ON public.action_log;

-- 3. Manager blocked until the owner allows it; manager access is owner-only.
DO $t$
BEGIN
    BEGIN
        PERFORM public.change_automation_control('e1e1e1e1-0000-4000-8000-000000000001',
               'e2e2e2e2-0000-4000-8000-000000000002', 'manager', false, NULL, NULL);
        RAISE EXCEPTION 'manager resumed without permission';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        PERFORM public.change_automation_control('e1e1e1e1-0000-4000-8000-000000000001',
               'e2e2e2e2-0000-4000-8000-000000000002', 'manager', NULL, true, NULL);
        RAISE EXCEPTION 'manager granted itself access';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    IF has_function_privilege('authenticated',
           'public.change_automation_control(uuid, uuid, text, boolean, boolean, text)', 'EXECUTE')
       OR has_function_privilege('anon',
           'public.change_automation_control(uuid, uuid, text, boolean, boolean, text)', 'EXECUTE') THEN
        RAISE EXCEPTION 'clients may call the kill-switch function directly';
    END IF;
END
$t$;
ROLLBACK;
\echo 'atomic kill-switch change checks passed'
