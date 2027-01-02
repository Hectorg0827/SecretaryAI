-- Run on disposable staging database after compliance department + market migration.
\set ON_ERROR_STOP on
BEGIN;
DO $market$
DECLARE
    a uuid; b uuid; owner_a uuid; owner_b uuid; viewer_a uuid;
    case_id uuid; p jsonb; denied boolean;
BEGIN
    IF NOT public.compliance_market_access_ready()
        OR has_function_privilege('authenticated','public.compliance_market_access_ready()','EXECUTE')
        OR NOT has_function_privilege('service_role','public.compliance_market_access_ready()','EXECUTE')
        OR has_table_privilege('authenticated','public.compliance_filing_packets','INSERT')
    THEN RAISE EXCEPTION 'Market access migration or grants not ready'; END IF;
    INSERT INTO public.companies(name) VALUES ('Market synthetic A') RETURNING id INTO a;
    INSERT INTO public.companies(name) VALUES ('Market synthetic B') RETURNING id INTO b;
    INSERT INTO public.users(company_id,email,hashed_password,role)
        VALUES (a,'market-owner-a@example.invalid','hash','owner') RETURNING id INTO owner_a;
    INSERT INTO public.users(company_id,email,hashed_password,role)
        VALUES (b,'market-owner-b@example.invalid','hash','owner') RETURNING id INTO owner_b;
    INSERT INTO public.users(company_id,email,hashed_password,role)
        VALUES (a,'market-viewer-a@example.invalid','hash','viewer') RETURNING id INTO viewer_a;
    p := jsonb_build_object('home_state','NY','destination_state','MA','program','nonresident_vendor',
        'category','wine','activity','Supply wholesalers','last_actor',owner_a,'last_note','Draft created');
    INSERT INTO public.compliance_filing_packets(company_id,packet_type,jurisdiction_code,status,payload,created_by)
        VALUES (a,'permit_application_prep','US-MA','draft',jsonb_build_object('market_access',p),owner_a)
        RETURNING id INTO case_id;
    IF (SELECT count(*) FROM public.compliance_department_events WHERE subject_id=case_id AND subject_type='filing_packet') <> 1
        THEN RAISE EXCEPTION 'Creation event not atomic'; END IF;
    denied := false;
    BEGIN
        UPDATE public.compliance_filing_packets SET status='ready_for_review' WHERE id=case_id;
    EXCEPTION WHEN raise_exception THEN denied := true; END;
    IF NOT denied OR (SELECT status FROM public.compliance_filing_packets WHERE id=case_id) <> 'draft'
        THEN RAISE EXCEPTION 'Missing review evidence not rejected atomically'; END IF;
    p := p || jsonb_build_object('source_url','https://example.invalid/agency','review_note','Review exact scope',
        'checklist',jsonb_build_array('scope','entity','documents','obligations'));
    UPDATE public.compliance_filing_packets SET status='ready_for_review',payload=jsonb_build_object('market_access',p) WHERE id=case_id;
    denied := false;
    BEGIN
        UPDATE public.compliance_filing_packets SET status='signed_off',signed_by=owner_a,signed_at=now(),
            payload=jsonb_build_object('market_access',p || jsonb_build_object('last_actor',owner_b)) WHERE id=case_id;
    EXCEPTION WHEN raise_exception THEN denied := true; END;
    IF NOT denied THEN RAISE EXCEPTION 'Cross-company actor accepted'; END IF;
    denied := false;
    BEGIN
        UPDATE public.compliance_filing_packets SET status='signed_off',signed_by=owner_a,signed_at=now(),
            payload=jsonb_build_object('market_access',p || jsonb_build_object('last_actor',viewer_a)) WHERE id=case_id;
    EXCEPTION WHEN raise_exception THEN denied := true; END;
    IF NOT denied THEN RAISE EXCEPTION 'Unprivileged actor accepted'; END IF;
    p := p || jsonb_build_object('last_note','Confirmed agency scope');
    UPDATE public.compliance_filing_packets SET status='signed_off',signed_by=owner_a,signed_at=now(),
        payload=jsonb_build_object('market_access',p) WHERE id=case_id;
    UPDATE public.compliance_filing_packets SET status='submitted_externally',submitted_reference='SYNTHETIC' WHERE id=case_id;
    denied := false;
    BEGIN
        UPDATE public.compliance_filing_packets SET status='accepted' WHERE id=case_id;
    EXCEPTION WHEN raise_exception THEN denied := true; END;
    IF NOT denied THEN RAISE EXCEPTION 'Acceptance without authorization evidence allowed'; END IF;
    p := p || jsonb_build_object('authorization_number','SYNTHETIC','issued_on','2020-01-01','expires_on','2030-01-01');
    UPDATE public.compliance_filing_packets SET status='accepted',certificate_url='https://example.invalid/receipt',
        payload=jsonb_build_object('market_access',p) WHERE id=case_id;
    IF (SELECT count(*) FROM public.compliance_department_events WHERE subject_id=case_id AND subject_type='filing_packet') <> 5
        THEN RAISE EXCEPTION 'Audit history count or atomic rollback failed'; END IF;
END;
$market$;
ROLLBACK;
