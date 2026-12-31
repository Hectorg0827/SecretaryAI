-- Disposable-database test for 20261221130000_team_link.sql.
-- Run ONLY against a throwaway local PostgreSQL (never staging/production):
--   psql -v ON_ERROR_STOP=1 -f scripts/test_team_link.sql
-- Creates minimal stubs (companies, users, auth.jwt(), Supabase roles),
-- applies the migration, checks RLS, grants and append-only behaviour, and
-- rolls everything back.
\set ON_ERROR_STOP 1
BEGIN;

DO $roles$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN CREATE ROLE anon NOLOGIN; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN CREATE ROLE authenticated NOLOGIN; END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN CREATE ROLE service_role NOLOGIN BYPASSRLS; END IF;
END
$roles$;
-- Mirror Supabase: the API service role bypasses RLS (rolled back with the test).
ALTER ROLE service_role BYPASSRLS;

CREATE SCHEMA IF NOT EXISTS auth;
CREATE OR REPLACE FUNCTION auth.jwt() RETURNS jsonb LANGUAGE sql STABLE AS $$
    SELECT coalesce(nullif(current_setting('request.jwt.claims', true), ''), '{}')::jsonb
$$;
GRANT USAGE ON SCHEMA auth TO anon, authenticated, service_role;
GRANT EXECUTE ON FUNCTION auth.jwt() TO anon, authenticated, service_role;

CREATE TABLE IF NOT EXISTS companies (id UUID PRIMARY KEY);
CREATE TABLE IF NOT EXISTS users (
    id UUID PRIMARY KEY, company_id UUID NOT NULL REFERENCES companies(id),
    role TEXT NOT NULL, is_active BOOLEAN NOT NULL DEFAULT TRUE
);
GRANT USAGE ON SCHEMA public TO anon, authenticated, service_role;

\ir ../backend/supabase/migrations/20261221130000_team_link.sql

INSERT INTO companies VALUES ('00000000-0000-0000-0000-0000000000a1'), ('00000000-0000-0000-0000-0000000000b1');
INSERT INTO users VALUES
  ('00000000-0000-0000-0000-00000000a001', '00000000-0000-0000-0000-0000000000a1', 'sales_rep', TRUE),
  ('00000000-0000-0000-0000-00000000a002', '00000000-0000-0000-0000-0000000000a1', 'back_office', TRUE),
  ('00000000-0000-0000-0000-00000000a003', '00000000-0000-0000-0000-0000000000a1', 'sales_rep', TRUE),
  ('00000000-0000-0000-0000-00000000b001', '00000000-0000-0000-0000-0000000000b1', 'owner', TRUE);

SET LOCAL ROLE service_role;
INSERT INTO team_link_requests (id, company_id, kind, requester_user_id, responder_user_id, topic, question, expires_at)
VALUES ('00000000-0000-0000-0000-0000000000f1', '00000000-0000-0000-0000-0000000000a1', 'ask',
        '00000000-0000-0000-0000-00000000a001', '00000000-0000-0000-0000-00000000a002',
        'logistics', 'When does container X arrive?', now() + interval '2 days');
INSERT INTO team_link_events (company_id, request_id, event, actor_user_id, requester_user_id, responder_user_id, topic)
VALUES ('00000000-0000-0000-0000-0000000000a1', '00000000-0000-0000-0000-0000000000f1', 'created',
        '00000000-0000-0000-0000-00000000a001', '00000000-0000-0000-0000-00000000a001',
        '00000000-0000-0000-0000-00000000a002', 'logistics');
RESET ROLE;

-- 1. Self-asks and non-internal audiences are refused.
DO $t$
BEGIN
    BEGIN
        INSERT INTO team_link_requests (company_id, kind, requester_user_id, responder_user_id, topic, question, expires_at)
        VALUES ('00000000-0000-0000-0000-0000000000a1', 'ask', '00000000-0000-0000-0000-00000000a001',
                '00000000-0000-0000-0000-00000000a001', 'x', 'q', now());
        RAISE EXCEPTION 'FAIL: self ask accepted';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
    BEGIN
        INSERT INTO team_link_requests (company_id, kind, audience, requester_user_id, responder_user_id, topic, question, expires_at)
        VALUES ('00000000-0000-0000-0000-0000000000a1', 'ask', 'partner', '00000000-0000-0000-0000-00000000a001',
                '00000000-0000-0000-0000-00000000a002', 'x', 'q', now());
        RAISE EXCEPTION 'FAIL: partner audience accepted';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
    BEGIN
        UPDATE team_link_requests SET status = 'delivered' WHERE id = '00000000-0000-0000-0000-0000000000f1';
        RAISE EXCEPTION 'FAIL: delivered without an answer';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
END
$t$;

-- 2. Events are append-only, even for the table owner.
DO $t$
BEGIN
    BEGIN
        UPDATE team_link_events SET topic = 'margins';
        RAISE EXCEPTION 'FAIL: event updated';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        DELETE FROM team_link_events;
        RAISE EXCEPTION 'FAIL: event deleted';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END
$t$;

-- 3. Grants: no client write, no TRUNCATE anywhere, service_role cannot touch events.
DO $t$
DECLARE
    v_table TEXT;
BEGIN
    FOREACH v_table IN ARRAY ARRAY['team_link_requests', 'team_link_preferences', 'team_link_auto_rules',
                                   'team_link_company_policy', 'team_link_suggestions', 'team_link_events'] LOOP
        IF has_table_privilege('anon', v_table, 'SELECT') THEN RAISE EXCEPTION 'FAIL: anon reads %', v_table; END IF;
        IF has_table_privilege('authenticated', v_table, 'INSERT,UPDATE,DELETE,TRUNCATE') THEN
            RAISE EXCEPTION 'FAIL: authenticated writes %', v_table;
        END IF;
        IF has_table_privilege('service_role', v_table, 'TRUNCATE') THEN RAISE EXCEPTION 'FAIL: service truncates %', v_table; END IF;
        IF NOT (SELECT relrowsecurity FROM pg_class WHERE oid = v_table::regclass) THEN
            RAISE EXCEPTION 'FAIL: RLS off on %', v_table;
        END IF;
    END LOOP;
    IF has_table_privilege('service_role', 'team_link_events', 'UPDATE,DELETE') THEN
        RAISE EXCEPTION 'FAIL: service_role can rewrite events';
    END IF;
    IF has_table_privilege('service_role', 'team_link_requests', 'DELETE') THEN
        RAISE EXCEPTION 'FAIL: service_role can delete requests';
    END IF;
END
$t$;

-- 3b. Unapproved drafts are never readable by client roles (requester or not).
DO $t$
BEGIN
    IF has_table_privilege('authenticated', 'team_link_requests', 'SELECT') THEN
        RAISE EXCEPTION 'FAIL: authenticated has table-wide SELECT on requests';
    END IF;
    IF has_column_privilege('authenticated', 'team_link_requests', 'draft_answer', 'SELECT')
       OR has_column_privilege('authenticated', 'team_link_requests', 'draft_sources', 'SELECT')
       OR has_column_privilege('authenticated', 'team_link_requests', 'draft_prepared_at', 'SELECT') THEN
        RAISE EXCEPTION 'FAIL: authenticated can read draft columns';
    END IF;
    IF NOT has_column_privilege('authenticated', 'team_link_requests', 'final_answer', 'SELECT') THEN
        RAISE EXCEPTION 'FAIL: participants cannot read delivered answers';
    END IF;
END
$t$;

-- 4. RLS: participants see their exchange; a teammate and another tenant do not.
SET LOCAL ROLE authenticated;
SELECT set_config('request.jwt.claims',
  '{"sub":"00000000-0000-0000-0000-00000000a002","company_id":"00000000-0000-0000-0000-0000000000a1"}', true);
DO $t$ BEGIN
    IF (SELECT count(id) FROM team_link_requests) <> 1 THEN RAISE EXCEPTION 'FAIL: responder cannot read'; END IF;
    IF (SELECT count(*) FROM team_link_events) <> 1 THEN RAISE EXCEPTION 'FAIL: responder cannot read events'; END IF;
END $t$;
SELECT set_config('request.jwt.claims',
  '{"sub":"00000000-0000-0000-0000-00000000a001","company_id":"00000000-0000-0000-0000-0000000000a1"}', true);
DO $t$ BEGIN
    IF (SELECT count(id) FROM team_link_requests) <> 1 THEN RAISE EXCEPTION 'FAIL: requester cannot read own request'; END IF;
    BEGIN
        PERFORM draft_answer FROM team_link_requests;
        RAISE EXCEPTION 'FAIL: requester read draft_answer';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END $t$;
SELECT set_config('request.jwt.claims',
  '{"sub":"00000000-0000-0000-0000-00000000a003","company_id":"00000000-0000-0000-0000-0000000000a1"}', true);
DO $t$ BEGIN
    IF (SELECT count(id) FROM team_link_requests) <> 0 THEN RAISE EXCEPTION 'FAIL: bystander teammate reads'; END IF;
    IF (SELECT count(*) FROM team_link_events) <> 0 THEN RAISE EXCEPTION 'FAIL: bystander reads events'; END IF;
END $t$;
SELECT set_config('request.jwt.claims',
  '{"sub":"00000000-0000-0000-0000-00000000a002","company_id":"00000000-0000-0000-0000-0000000000b1"}', true);
DO $t$ BEGIN
    IF (SELECT count(id) FROM team_link_requests) <> 0 THEN RAISE EXCEPTION 'FAIL: cross-tenant read'; END IF;
END $t$;
RESET ROLE;

SELECT 'team_link SQL tests: PASS' AS result;
ROLLBACK;
