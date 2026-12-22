-- Disposable-only PostgreSQL checks for the compliance department schema.
-- All changes roll back. No agency, tenant or provider writes.
\set ON_ERROR_STOP on
BEGIN;
DO $dept$
DECLARE
  a uuid; b uuid; owner_a uuid; viewer_a uuid; owner_b uuid;
  seed_id uuid; rule_id uuid; draft_id uuid; packet_id uuid; item_id uuid;
  denied boolean;
BEGIN
  -- Seeds: present, never verified, needs_source rows carry no value.
  IF (SELECT count(*) FROM public.compliance_rulebook_rules WHERE company_id IS NULL) < 300 THEN
    RAISE EXCEPTION 'Rulebook seeds missing';
  END IF;
  IF EXISTS (SELECT 1 FROM public.compliance_rulebook_rules
             WHERE company_id IS NULL AND status NOT IN ('unverified','needs_source')) THEN
    RAISE EXCEPTION 'A seed was pre-verified';
  END IF;
  IF EXISTS (SELECT 1 FROM public.compliance_rulebook_rules
             WHERE status = 'needs_source' AND (value_decimal IS NOT NULL OR value_text IS NOT NULL)) THEN
    RAISE EXCEPTION 'needs_source row carries a value';
  END IF;
  IF EXISTS (SELECT 1 FROM public.compliance_rulebook_rules
             WHERE jurisdiction_code = 'US' AND rule_kind = 'excise_rate' AND status <> 'needs_source') THEN
    RAISE EXCEPTION 'Federal excise rates must not be seeded with values';
  END IF;

  -- Grants: no client writes, no DELETE/TRUNCATE for runtime roles, RLS on.
  IF has_table_privilege('anon','public.compliance_rulebook_rules','SELECT')
     OR has_table_privilege('authenticated','public.compliance_excise_drafts','INSERT')
     OR has_table_privilege('service_role','public.compliance_excise_drafts','DELETE')
     OR has_table_privilege('service_role','public.compliance_department_events','UPDATE')
     OR has_table_privilege('service_role','public.compliance_rulebook_rules','TRUNCATE')
     OR has_table_privilege('authenticated','public.compliance_recalls','TRUNCATE')
     OR NOT has_table_privilege('service_role','public.compliance_journey_items','INSERT') THEN
    RAISE EXCEPTION 'Unsafe compliance department grants';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE n.nspname = 'public' AND c.relname IN (
               'compliance_jurisdictions','compliance_rulebook_rules','compliance_department_events',
               'compliance_excise_drafts','compliance_filing_packets','compliance_journey_items',
               'compliance_recalls','compliance_calendar_entries')
               AND NOT c.relrowsecurity) THEN
    RAISE EXCEPTION 'RLS not enabled on a compliance department table';
  END IF;

  INSERT INTO public.companies(name) VALUES ('Dept synthetic A') RETURNING id INTO a;
  INSERT INTO public.companies(name) VALUES ('Dept synthetic B') RETURNING id INTO b;
  INSERT INTO public.users(company_id,email,hashed_password,role)
    VALUES (a,'dept-owner-a@example.invalid','hash','owner') RETURNING id INTO owner_a;
  INSERT INTO public.users(company_id,email,hashed_password,role)
    VALUES (a,'dept-viewer-a@example.invalid','hash','viewer') RETURNING id INTO viewer_a;
  INSERT INTO public.users(company_id,email,hashed_password,role)
    VALUES (b,'dept-owner-b@example.invalid','hash','owner') RETURNING id INTO owner_b;

  SELECT id INTO seed_id FROM public.compliance_rulebook_rules
   WHERE company_id IS NULL AND rule_key = 'excise_rate' AND jurisdiction_code = 'US-NY'
     AND product_category = 'wine';

  -- Seeds immutable.
  denied := false;
  BEGIN
    UPDATE public.compliance_rulebook_rules SET value_decimal = 1 WHERE id = seed_id;
  EXCEPTION WHEN insufficient_privilege THEN denied := true; END;
  IF NOT denied THEN RAISE EXCEPTION 'Seed rule was editable'; END IF;

  -- Verified needs evidence.
  denied := false;
  BEGIN
    INSERT INTO public.compliance_rulebook_rules (company_id, rule_key, rule_kind, jurisdiction_code,
      product_category, title, value_decimal, status, checked_by)
    VALUES (a,'excise_rate','excise_rate','US-NY','wine','NY wine', 0.30, 'verified', owner_a);
  EXCEPTION WHEN check_violation THEN denied := true; END;
  IF NOT denied THEN RAISE EXCEPTION 'Verified rule without link/date accepted'; END IF;

  -- Verifier must be an owner/manager of the same company.
  FOREACH rule_id IN ARRAY ARRAY[viewer_a, owner_b] LOOP
    denied := false;
    BEGIN
      INSERT INTO public.compliance_rulebook_rules (company_id, rule_key, rule_kind, jurisdiction_code,
        product_category, title, value_decimal, status, checked_by, source_url, last_checked_at)
      VALUES (a,'excise_rate','excise_rate','US-NY','wine','NY wine', 0.30, 'verified', rule_id,
              'https://example.invalid/rates', now());
    EXCEPTION WHEN insufficient_privilege OR foreign_key_violation THEN denied := true; END;
    IF NOT denied THEN RAISE EXCEPTION 'Unauthorized verifier accepted'; END IF;
  END LOOP;

  INSERT INTO public.compliance_rulebook_rules (company_id, rule_key, rule_kind, jurisdiction_code,
    product_category, title, value_decimal, value_unit, status, checked_by, source_url,
    last_checked_at, version, supersedes_id, created_by)
  VALUES (a,'excise_rate','excise_rate','US-NY','wine','NY wine', 0.30, 'USD_per_wine_gallon',
          'verified', owner_a, 'https://example.invalid/rates', now(), 2, seed_id, owner_a)
  RETURNING id INTO rule_id;

  -- Verified evidence immutable; only retirement allowed.
  denied := false;
  BEGIN
    UPDATE public.compliance_rulebook_rules SET value_decimal = 9 WHERE id = rule_id;
  EXCEPTION WHEN insufficient_privilege THEN denied := true; END;
  IF NOT denied THEN RAISE EXCEPTION 'Verified value was edited in place'; END IF;
  UPDATE public.compliance_rulebook_rules SET status = 'retired' WHERE id = rule_id;

  -- Hemp rules must re-check within 30 days.
  denied := false;
  BEGIN
    INSERT INTO public.compliance_rulebook_rules (company_id, rule_key, rule_kind, jurisdiction_code,
      product_category, title, status, recheck_interval_days)
    VALUES (a,'product_eligibility.hemp_thc','product_eligibility','US-NY','hemp_thc','Hemp',
            'proposed', 365);
  EXCEPTION WHEN check_violation THEN denied := true; END;
  IF NOT denied THEN RAISE EXCEPTION 'Hemp rule accepted a long re-check interval'; END IF;

  -- History is append-only and tenant-bound.
  INSERT INTO public.compliance_department_events (company_id, subject_type, subject_id, event_type, actor_id)
  VALUES (a,'rule',rule_id,'verified',owner_a);
  denied := false;
  BEGIN
    INSERT INTO public.compliance_department_events (company_id, subject_type, subject_id, event_type, actor_id)
    VALUES (b,'rule',rule_id,'verified',owner_b);
  EXCEPTION WHEN insufficient_privilege THEN denied := true; END;
  IF NOT denied THEN RAISE EXCEPTION 'Cross-tenant rule history accepted'; END IF;
  denied := false;
  BEGIN
    UPDATE public.compliance_department_events SET note = 'x' WHERE company_id = a;
  EXCEPTION WHEN insufficient_privilege THEN denied := true; END;
  IF NOT denied THEN RAISE EXCEPTION 'History was editable'; END IF;

  -- Excise drafts: blockers prevent review; figures immutable; filed needs reference.
  INSERT INTO public.compliance_excise_drafts (company_id, scope, jurisdiction_code, period_start,
    period_end, lines, blockers, created_by)
  VALUES (a,'state','US-NY','2026-11-01','2026-11-30','[]','[{"reason":"rate_not_verified"}]', owner_a)
  RETURNING id INTO draft_id;
  denied := false;
  BEGIN
    UPDATE public.compliance_excise_drafts SET status = 'ready_for_review' WHERE id = draft_id;
  EXCEPTION WHEN check_violation THEN denied := true; END;
  IF NOT denied THEN RAISE EXCEPTION 'Blocked draft moved to review'; END IF;
  denied := false;
  BEGIN
    UPDATE public.compliance_excise_drafts SET blockers = '[]' WHERE id = draft_id;
  EXCEPTION WHEN insufficient_privilege THEN denied := true; END;
  IF NOT denied THEN RAISE EXCEPTION 'Draft figures were editable'; END IF;
  denied := false;
  BEGIN
    INSERT INTO public.compliance_excise_drafts (company_id, scope, jurisdiction_code, period_start,
      period_end, lines, created_by)
    VALUES (a,'state','US-NY','2026-11-01','2026-11-30','[]', owner_b);
  EXCEPTION WHEN insufficient_privilege THEN denied := true; END;
  IF NOT denied THEN RAISE EXCEPTION 'Cross-tenant draft author accepted'; END IF;

  -- Packets: cross-tenant draft refused; sign-off needs authorized signer.
  denied := false;
  BEGIN
    INSERT INTO public.compliance_filing_packets (company_id, packet_type, jurisdiction_code,
      excise_draft_id, created_by)
    VALUES (b,'ttb_excise_return_prep','US', draft_id, owner_b);
  EXCEPTION WHEN insufficient_privilege THEN denied := true; END;
  IF NOT denied THEN RAISE EXCEPTION 'Cross-tenant packet draft link accepted'; END IF;
  INSERT INTO public.compliance_filing_packets (company_id, packet_type, jurisdiction_code, created_by)
  VALUES (a,'ttb_excise_return_prep','US', owner_a) RETURNING id INTO packet_id;
  denied := false;
  BEGIN
    UPDATE public.compliance_filing_packets SET status = 'signed_off', signed_by = viewer_a,
      signed_at = now() WHERE id = packet_id;
  EXCEPTION WHEN insufficient_privilege THEN denied := true; END;
  IF NOT denied THEN RAISE EXCEPTION 'Viewer signed a packet'; END IF;
  denied := false;
  BEGIN
    UPDATE public.compliance_filing_packets SET status = 'submitted_externally', signed_by = owner_a,
      signed_at = now() WHERE id = packet_id;
  EXCEPTION WHEN check_violation THEN denied := true; END;
  IF NOT denied THEN RAISE EXCEPTION 'Submitted packet without reference accepted'; END IF;

  -- A packet keeps its deadline evidence after the deadline rule is re-verified
  -- (old version retired), and can still advance; a retired rule cannot be
  -- newly assigned.
  INSERT INTO public.compliance_rulebook_rules (company_id, rule_key, rule_kind, jurisdiction_code,
    title, value_json, status, checked_by, source_url, last_checked_at, created_by)
  VALUES (a,'excise_return.due_rule','filing_deadline','US','Synthetic deadline',
          '{"day_of_following_month": 15}', 'verified', owner_a,
          'https://example.invalid/due', now(), owner_a)
  RETURNING id INTO rule_id;
  INSERT INTO public.compliance_filing_packets (company_id, packet_type, jurisdiction_code,
    due_rule_id, due_on, created_by)
  VALUES (a,'ttb_excise_return_prep','US', rule_id, '2026-12-15', owner_a) RETURNING id INTO packet_id;
  UPDATE public.compliance_rulebook_rules SET status = 'retired' WHERE id = rule_id;
  UPDATE public.compliance_filing_packets SET status = 'ready_for_review' WHERE id = packet_id;
  UPDATE public.compliance_filing_packets SET status = 'void' WHERE id = packet_id;
  denied := false;
  BEGIN
    INSERT INTO public.compliance_filing_packets (company_id, packet_type, jurisdiction_code,
      due_rule_id, created_by)
    VALUES (a,'ttb_excise_return_prep','US', rule_id, owner_a);
  EXCEPTION WHEN insufficient_privilege THEN denied := true; END;
  IF NOT denied THEN RAISE EXCEPTION 'Retired deadline rule was newly assigned'; END IF;

  -- Journey and recalls: tenant-bound, no deletion.
  INSERT INTO public.compliance_journey_items (company_id, stage, item_type, title, created_by)
  VALUES (a,'labels','cola_application','COLA for Brand X', owner_a) RETURNING id INTO item_id;
  denied := false;
  BEGIN
    DELETE FROM public.compliance_journey_items WHERE id = item_id;
  EXCEPTION WHEN insufficient_privilege THEN denied := true; END;
  IF NOT denied THEN RAISE EXCEPTION 'Journey item was deletable'; END IF;
  denied := false;
  BEGIN
    UPDATE public.compliance_journey_items SET company_id = b WHERE id = item_id;
  EXCEPTION WHEN insufficient_privilege THEN denied := true; END;
  IF NOT denied THEN RAISE EXCEPTION 'Journey item changed company'; END IF;
  INSERT INTO public.compliance_recalls (company_id, sku, lot_code, reason, opened_by)
  VALUES (a,'SKU1','LOT1','Synthetic recall reason', owner_a);
  INSERT INTO public.compliance_calendar_entries (company_id, title, due_on, created_by)
  VALUES (a,'Synthetic reminder','2027-01-05', owner_a);
END
$dept$;

-- RLS: an authenticated tenant sees its rows plus shared seeds only.
SELECT set_config('request.jwt.claims',
  json_build_object('company_id', (SELECT id FROM public.companies WHERE name = 'Dept synthetic B'))::text, true);
SET LOCAL ROLE authenticated;
DO $rls$
BEGIN
  IF EXISTS (SELECT 1 FROM public.compliance_rulebook_rules WHERE company_id IS NOT NULL)
     OR EXISTS (SELECT 1 FROM public.compliance_journey_items)
     OR EXISTS (SELECT 1 FROM public.compliance_recalls)
     OR EXISTS (SELECT 1 FROM public.compliance_department_events) THEN
    RAISE EXCEPTION 'Tenant B can see tenant A compliance rows';
  END IF;
  IF NOT EXISTS (SELECT 1 FROM public.compliance_rulebook_rules WHERE company_id IS NULL) THEN
    RAISE EXCEPTION 'Shared seeds not readable';
  END IF;
END
$rls$;
RESET ROLE;
ROLLBACK;
