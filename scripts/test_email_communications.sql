-- Disposable-PostgreSQL checks for 20261221100000_email_communications.sql.
-- Requires companies, auth.jwt() shim and Supabase-like roles (validate_schema.sh).
\set ON_ERROR_STOP 1
BEGIN;
INSERT INTO public.companies(id, name) VALUES
  ('aaaaaaaa-0000-0000-0000-00000000e001', 'Email Co A'),
  ('aaaaaaaa-0000-0000-0000-00000000e002', 'Email Co B');

INSERT INTO public.email_triage(id, company_id, provider, provider_message_id, category, confidence,
    method, priority, matters, suggested_action)
VALUES ('bbbbbbbb-0000-0000-0000-00000000e001', 'aaaaaaaa-0000-0000-0000-00000000e001', 'gmail', 'm1',
        'order', 0.900, 'keyword_rule', 'high', true, '{"kind":"review_order"}');

DO $t$
DECLARE r text;
BEGIN
  -- Unknown category is rejected.
  BEGIN
    INSERT INTO public.email_triage(company_id, provider, provider_message_id, category, confidence,
        method, priority, matters, suggested_action)
    VALUES ('aaaaaaaa-0000-0000-0000-00000000e001', 'gmail', 'm2', 'wire_money', 0.5, 'ai', 'low', false, '{}');
    RAISE EXCEPTION 'bad category accepted';
  EXCEPTION WHEN check_violation THEN NULL; END;
  -- Same provider message twice is rejected (idempotent sync).
  BEGIN
    INSERT INTO public.email_triage(company_id, provider, provider_message_id, category, confidence,
        method, priority, matters, suggested_action)
    VALUES ('aaaaaaaa-0000-0000-0000-00000000e001', 'gmail', 'm1', 'order', 0.5, 'ai', 'low', false, '{}');
    RAISE EXCEPTION 'duplicate message accepted';
  EXCEPTION WHEN unique_violation THEN NULL; END;
  -- An extraction cannot point at another company's email.
  BEGIN
    INSERT INTO public.email_attachment_extractions(company_id, triage_id, filename, content_sha256,
        file_type, doc_kind, classification_confidence, route_module)
    VALUES ('aaaaaaaa-0000-0000-0000-00000000e002', 'bbbbbbbb-0000-0000-0000-00000000e001', 'x.pdf',
            repeat('a', 64), 'pdf', 'invoice', 0.9, 'cost_check');
    RAISE EXCEPTION 'cross-tenant triage link accepted';
  EXCEPTION WHEN foreign_key_violation THEN NULL; END;
  -- A reviewed extraction must name its reviewer.
  BEGIN
    INSERT INTO public.email_attachment_extractions(company_id, filename, content_sha256, file_type,
        doc_kind, classification_confidence, route_module, status)
    VALUES ('aaaaaaaa-0000-0000-0000-00000000e001', 'x.pdf', repeat('a', 64), 'pdf', 'invoice', 0.9,
            'cost_check', 'accepted');
    RAISE EXCEPTION 'accepted without reviewer';
  EXCEPTION WHEN check_violation THEN NULL; END;

  -- RLS enabled, no browser grants, no DELETE/TRUNCATE for API roles on data tables.
  FOREACH r IN ARRAY ARRAY['email_triage','email_sender_rules','email_attachment_extractions','email_followups'] LOOP
    IF NOT (SELECT relrowsecurity FROM pg_class WHERE oid = ('public.' || r)::regclass) THEN
      RAISE EXCEPTION '% lacks RLS', r;
    END IF;
    IF has_table_privilege('anon', 'public.' || r, 'SELECT')
       OR has_table_privilege('authenticated', 'public.' || r, 'SELECT')
       OR has_table_privilege('authenticated', 'public.' || r, 'INSERT') THEN
      RAISE EXCEPTION '% grants browser access', r;
    END IF;
    IF has_table_privilege('service_role', 'public.' || r, 'TRUNCATE')
       OR has_table_privilege('authenticated', 'public.' || r, 'TRUNCATE') THEN
      RAISE EXCEPTION '% grants TRUNCATE', r;
    END IF;
    IF r <> 'email_sender_rules' AND has_table_privilege('service_role', 'public.' || r, 'DELETE') THEN
      RAISE EXCEPTION '% grants service DELETE', r;
    END IF;
    IF NOT has_table_privilege('service_role', 'public.' || r, 'INSERT') THEN
      RAISE EXCEPTION '% service role cannot insert', r;
    END IF;
  END LOOP;
END
$t$;

-- Tenant policy: a role subject to RLS sees only its JWT company.
CREATE ROLE email_rls_probe NOLOGIN;
GRANT SELECT ON public.email_triage TO email_rls_probe;
GRANT USAGE ON SCHEMA auth TO email_rls_probe;
SET LOCAL ROLE email_rls_probe;
SELECT set_config('request.jwt.claims', '{"company_id":"aaaaaaaa-0000-0000-0000-00000000e002"}', true);
DO $t$ BEGIN
  IF (SELECT count(*) FROM public.email_triage) <> 0 THEN RAISE EXCEPTION 'cross-tenant read'; END IF;
END $t$;
SELECT set_config('request.jwt.claims', '{"company_id":"aaaaaaaa-0000-0000-0000-00000000e001"}', true);
DO $t$ BEGIN
  IF (SELECT count(*) FROM public.email_triage) <> 1 THEN RAISE EXCEPTION 'own tenant hidden'; END IF;
END $t$;
RESET ROLE;
ROLLBACK;
SELECT 'email communications checks passed';
