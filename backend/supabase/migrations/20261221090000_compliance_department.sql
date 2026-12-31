-- Compliance department: verified rulebook, excise drafts, filing packets,
-- product journey, recalls and calendar entries.
--
-- Legal-data rule: a rule may be 'verified' only with source_url, last_checked_at
-- and checked_by (an active owner/manager of the same company). Shared seed rows
-- (company_id IS NULL) are never verified and are immutable. No table here
-- files or sends anything to a government system.

CREATE TABLE IF NOT EXISTS public.compliance_jurisdictions (
    code text PRIMARY KEY CHECK (code ~ '^[A-Z]{2}(-[A-Z0-9]{1,3}(-(CO|CI)-[A-Z0-9_]{1,40})?)?$'),
    level text NOT NULL CHECK (level IN ('country','state','county','city')),
    parent_code text REFERENCES public.compliance_jurisdictions(code) ON DELETE RESTRICT,
    name text NOT NULL CHECK (length(btrim(name)) > 0),
    CHECK ((level = 'country') = (parent_code IS NULL))
);

CREATE TABLE IF NOT EXISTS public.compliance_rulebook_rules (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid REFERENCES public.companies(id) ON DELETE RESTRICT,
    rule_key text NOT NULL CHECK (rule_key ~ '^[a-z0-9_.]{3,120}$'),
    rule_kind text NOT NULL CHECK (rule_kind IN (
        'excise_rate','filing_deadline','reporting_frequency','license_requirement',
        'brand_registration','registration_fee','label_requirement','price_posting',
        'franchise','import_requirement','export_requirement','trade_practice',
        'product_eligibility','recall','other')),
    jurisdiction_code text NOT NULL REFERENCES public.compliance_jurisdictions(code) ON DELETE RESTRICT,
    product_category text NOT NULL DEFAULT 'all' CHECK (product_category IN
        ('wine','spirits','beer','non_alcoholic','hemp_thc','all')),
    direction text NOT NULL DEFAULT 'any' CHECK (direction IN ('domestic','import','export','any')),
    title text NOT NULL CHECK (length(btrim(title)) BETWEEN 3 AND 200),
    value_decimal numeric(20,6),
    value_unit text CHECK (value_unit IS NULL OR length(value_unit) <= 40),
    value_text text CHECK (value_text IS NULL OR length(value_text) <= 2000),
    value_json jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(value_json) = 'object'),
    source_url text CHECK (source_url IS NULL OR source_url ~ '^https://[^[:space:]]+$'),
    last_checked_at timestamptz,
    checked_by uuid REFERENCES public.users(id) ON DELETE RESTRICT,
    status text NOT NULL DEFAULT 'proposed' CHECK (status IN
        ('needs_source','unverified','proposed','verified','retired')),
    recheck_interval_days integer NOT NULL DEFAULT 365 CHECK (recheck_interval_days BETWEEN 1 AND 730),
    effective_from date,
    effective_to date,
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    supersedes_id uuid REFERENCES public.compliance_rulebook_rules(id) ON DELETE RESTRICT,
    notes text NOT NULL DEFAULT '' CHECK (length(notes) <= 2000),
    created_by uuid REFERENCES public.users(id) ON DELETE RESTRICT,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK (status <> 'verified' OR (source_url IS NOT NULL AND last_checked_at IS NOT NULL
                                    AND checked_by IS NOT NULL AND company_id IS NOT NULL)),
    CHECK (status <> 'needs_source' OR (value_decimal IS NULL AND value_text IS NULL)),
    CHECK (company_id IS NOT NULL OR status IN ('unverified','needs_source')),
    CHECK (product_category <> 'hemp_thc' OR recheck_interval_days <= 30),
    CHECK (effective_to IS NULL OR effective_from IS NULL OR effective_to >= effective_from)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_rulebook_seed_identity
    ON public.compliance_rulebook_rules (rule_key, jurisdiction_code, product_category, direction, version)
    WHERE company_id IS NULL;
CREATE INDEX IF NOT EXISTS idx_rulebook_company_lookup
    ON public.compliance_rulebook_rules (company_id, rule_key, jurisdiction_code);
CREATE INDEX IF NOT EXISTS idx_rulebook_supersedes ON public.compliance_rulebook_rules (supersedes_id);

-- Guard: verifier is an active owner/manager of THAT company; seeds immutable;
-- verified values never edited in place (only retirement); allowed transitions.
CREATE FUNCTION public.compliance_rulebook_rule_guard()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public
AS $guard$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Rulebook history is retained; retire a rule instead' USING ERRCODE = '42501';
    END IF;
    IF TG_OP = 'UPDATE' THEN
        IF OLD.company_id IS NULL THEN
            RAISE EXCEPTION 'Shared seed rules are immutable; verify into a company copy' USING ERRCODE = '42501';
        END IF;
        IF NEW.company_id IS DISTINCT FROM OLD.company_id OR NEW.id <> OLD.id
           OR NEW.rule_key <> OLD.rule_key OR NEW.jurisdiction_code <> OLD.jurisdiction_code
           OR NEW.product_category <> OLD.product_category OR NEW.version <> OLD.version
           OR NEW.supersedes_id IS DISTINCT FROM OLD.supersedes_id THEN
            RAISE EXCEPTION 'Rule identity is immutable' USING ERRCODE = '42501';
        END IF;
        IF OLD.status = 'retired' THEN
            RAISE EXCEPTION 'Retired rules are immutable' USING ERRCODE = '42501';
        END IF;
        IF OLD.status = 'verified' AND NEW.status <> 'retired' THEN
            RAISE EXCEPTION 'Verified rules change only by a new version' USING ERRCODE = '42501';
        END IF;
        IF OLD.status = 'verified' AND (NEW.value_decimal IS DISTINCT FROM OLD.value_decimal
           OR NEW.value_text IS DISTINCT FROM OLD.value_text OR NEW.value_json <> OLD.value_json
           OR NEW.source_url IS DISTINCT FROM OLD.source_url
           OR NEW.checked_by IS DISTINCT FROM OLD.checked_by
           OR NEW.last_checked_at IS DISTINCT FROM OLD.last_checked_at) THEN
            RAISE EXCEPTION 'Verified evidence is immutable' USING ERRCODE = '42501';
        END IF;
        IF OLD.status = 'proposed' AND NEW.status NOT IN ('proposed','verified','retired') THEN
            RAISE EXCEPTION 'Invalid rule status transition' USING ERRCODE = '42501';
        END IF;
        NEW.updated_at := now();
    END IF;
    IF NEW.company_id IS NOT NULL AND NEW.status = 'verified'
       AND (TG_OP = 'INSERT' OR OLD.status <> 'verified') THEN
        IF NOT EXISTS (SELECT 1 FROM public.users u
                        WHERE u.id = NEW.checked_by AND u.company_id = NEW.company_id
                          AND u.is_active IS TRUE AND u.role IN ('owner','manager')) THEN
            RAISE EXCEPTION 'Rule verifier is not an authorized person of this company' USING ERRCODE = '42501';
        END IF;
    END IF;
    IF NEW.supersedes_id IS NOT NULL AND TG_OP = 'INSERT' AND NOT EXISTS (
        SELECT 1 FROM public.compliance_rulebook_rules p
         WHERE p.id = NEW.supersedes_id
           AND (p.company_id IS NULL OR p.company_id = NEW.company_id)) THEN
        RAISE EXCEPTION 'Superseded rule belongs to another company' USING ERRCODE = '42501';
    END IF;
    IF NEW.created_by IS NOT NULL AND NEW.company_id IS NOT NULL AND TG_OP = 'INSERT'
       AND NOT EXISTS (SELECT 1 FROM public.users u
                        WHERE u.id = NEW.created_by AND u.company_id = NEW.company_id) THEN
        RAISE EXCEPTION 'Rule author belongs to another company' USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END
$guard$;

CREATE TRIGGER trg_compliance_rulebook_rule_guard
BEFORE INSERT OR UPDATE OR DELETE ON public.compliance_rulebook_rules
FOR EACH ROW EXECUTE FUNCTION public.compliance_rulebook_rule_guard();

-- Append-only history for every rulebook action and every filing/journey/recall step.
CREATE TABLE IF NOT EXISTS public.compliance_department_events (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES public.companies(id) ON DELETE RESTRICT,
    subject_type text NOT NULL CHECK (subject_type IN
        ('rule','excise_draft','filing_packet','journey_item','recall','calendar_entry')),
    subject_id uuid NOT NULL,
    event_type text NOT NULL CHECK (event_type ~ '^[a-z_]{3,40}$'),
    from_status text,
    to_status text,
    actor_id uuid REFERENCES public.users(id) ON DELETE RESTRICT,
    source_url text CHECK (source_url IS NULL OR source_url ~ '^https://[^[:space:]]+$'),
    note text NOT NULL DEFAULT '' CHECK (length(note) <= 2000),
    snapshot jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(snapshot) = 'object'),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_compliance_dept_events_subject
    ON public.compliance_department_events (company_id, subject_type, subject_id, created_at);

CREATE FUNCTION public.compliance_department_event_guard()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public
AS $guard$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'Compliance history is append-only' USING ERRCODE = '42501';
    END IF;
    IF NEW.actor_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM public.users u WHERE u.id = NEW.actor_id AND u.company_id = NEW.company_id) THEN
        RAISE EXCEPTION 'History actor belongs to another company' USING ERRCODE = '42501';
    END IF;
    IF NEW.subject_type = 'rule' AND NOT EXISTS (
        SELECT 1 FROM public.compliance_rulebook_rules r
         WHERE r.id = NEW.subject_id AND (r.company_id IS NULL OR r.company_id = NEW.company_id)) THEN
        RAISE EXCEPTION 'History subject belongs to another company' USING ERRCODE = '42501';
    END IF;
    RETURN NEW;
END
$guard$;

CREATE TRIGGER trg_compliance_department_event_guard
BEFORE INSERT OR UPDATE OR DELETE ON public.compliance_department_events
FOR EACH ROW EXECUTE FUNCTION public.compliance_department_event_guard();

CREATE TABLE IF NOT EXISTS public.compliance_excise_drafts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES public.companies(id) ON DELETE RESTRICT,
    scope text NOT NULL CHECK (scope IN ('federal','state')),
    jurisdiction_code text NOT NULL REFERENCES public.compliance_jurisdictions(code) ON DELETE RESTRICT,
    period_start date NOT NULL,
    period_end date NOT NULL CHECK (period_end >= period_start),
    status text NOT NULL DEFAULT 'draft' CHECK (status IN
        ('draft','ready_for_review','approved_for_manual_filing','filed_externally','void')),
    source_label text NOT NULL DEFAULT '' CHECK (length(source_label) <= 120),
    lines jsonb NOT NULL CHECK (jsonb_typeof(lines) = 'array'),
    blockers jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(blockers) = 'array'),
    totals jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(totals) = 'object'),
    rules_used jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(rules_used) = 'array'),
    grand_total_tax_due numeric(18,2),
    created_by uuid NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
    created_at timestamptz NOT NULL DEFAULT now(),
    reviewed_by uuid REFERENCES public.users(id) ON DELETE RESTRICT,
    reviewed_at timestamptz,
    external_reference text CHECK (external_reference IS NULL OR length(external_reference) <= 200),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK (status IN ('draft','void') OR blockers = '[]'::jsonb),
    CHECK (status <> 'filed_externally' OR external_reference IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS idx_compliance_excise_drafts_company
    ON public.compliance_excise_drafts (company_id, period_end DESC);

CREATE TABLE IF NOT EXISTS public.compliance_filing_packets (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES public.companies(id) ON DELETE RESTRICT,
    packet_type text NOT NULL CHECK (packet_type IN (
        'ttb_excise_return_prep','ttb_operations_report_prep','state_excise_return_prep',
        'permit_application_prep','permit_amendment_prep','other')),
    jurisdiction_code text NOT NULL REFERENCES public.compliance_jurisdictions(code) ON DELETE RESTRICT,
    period_start date,
    period_end date,
    due_on date,
    due_rule_id uuid REFERENCES public.compliance_rulebook_rules(id) ON DELETE RESTRICT,
    excise_draft_id uuid REFERENCES public.compliance_excise_drafts(id) ON DELETE RESTRICT,
    status text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','ready_for_review','signed_off',
        'submitted_externally','accepted','rejected','void')),
    payload jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(payload) = 'object'),
    signed_by uuid REFERENCES public.users(id) ON DELETE RESTRICT,
    signed_at timestamptz,
    submitted_reference text CHECK (submitted_reference IS NULL OR length(submitted_reference) <= 200),
    certificate_url text CHECK (certificate_url IS NULL OR certificate_url ~ '^https://[^[:space:]]+$'),
    created_by uuid NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK (status NOT IN ('signed_off','submitted_externally','accepted','rejected')
           OR (signed_by IS NOT NULL AND signed_at IS NOT NULL)),
    CHECK (status NOT IN ('submitted_externally','accepted','rejected') OR submitted_reference IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS idx_compliance_filing_packets_company
    ON public.compliance_filing_packets (company_id, created_at DESC);

CREATE TABLE IF NOT EXISTS public.compliance_journey_items (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES public.companies(id) ON DELETE RESTRICT,
    stage text NOT NULL CHECK (stage IN ('licenses_permits','product_approval','labels','brand_registration')),
    item_type text NOT NULL CHECK (item_type ~ '^[a-z_]{3,60}$'),
    title text NOT NULL CHECK (length(btrim(title)) BETWEEN 2 AND 200),
    jurisdiction_code text REFERENCES public.compliance_jurisdictions(code) ON DELETE RESTRICT,
    product_category text CHECK (product_category IS NULL OR product_category IN
        ('wine','spirits','beer','non_alcoholic','hemp_thc','all')),
    direction text NOT NULL DEFAULT 'any' CHECK (direction IN ('domestic','import','export','any')),
    sku text CHECK (sku IS NULL OR length(sku) <= 80),
    brand_name text CHECK (brand_name IS NULL OR length(brand_name) <= 200),
    status text NOT NULL DEFAULT 'not_started' CHECK (status IN ('not_started','in_progress',
        'submitted','approved','rejected','expired','waived','not_applicable')),
    reference_number text CHECK (reference_number IS NULL OR length(reference_number) <= 120),
    issued_on date,
    expires_on date,
    due_on date,
    renewal_reminder_days integer NOT NULL DEFAULT 90 CHECK (renewal_reminder_days BETWEEN 0 AND 730),
    document_url text CHECK (document_url IS NULL OR document_url ~ '^https://[^[:space:]]+$'),
    checklist jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(checklist) = 'array'),
    details jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(details) = 'object'),
    created_by uuid NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_compliance_journey_company
    ON public.compliance_journey_items (company_id, stage, expires_on);

CREATE TABLE IF NOT EXISTS public.compliance_recalls (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES public.companies(id) ON DELETE RESTRICT,
    sku text NOT NULL CHECK (length(btrim(sku)) BETWEEN 1 AND 80),
    lot_code text NOT NULL CHECK (length(btrim(lot_code)) BETWEEN 1 AND 80),
    reason text NOT NULL CHECK (length(btrim(reason)) BETWEEN 5 AND 2000),
    severity text NOT NULL DEFAULT 'undetermined' CHECK (severity IN ('undetermined','low','medium','high')),
    status text NOT NULL DEFAULT 'open' CHECK (status IN ('open','investigating','notifying','retrieving','closed')),
    affected jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(affected) = 'object'),
    steps jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(steps) = 'array'),
    opened_by uuid NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
    opened_at timestamptz NOT NULL DEFAULT now(),
    closed_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK ((status = 'closed') = (closed_at IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS idx_compliance_recalls_lookup ON public.compliance_recalls (company_id, sku, lot_code);

CREATE TABLE IF NOT EXISTS public.compliance_calendar_entries (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES public.companies(id) ON DELETE RESTRICT,
    title text NOT NULL CHECK (length(btrim(title)) BETWEEN 2 AND 200),
    due_on date NOT NULL,
    kind text NOT NULL DEFAULT 'manual' CHECK (kind ~ '^[a-z_]{3,40}$'),
    jurisdiction_code text REFERENCES public.compliance_jurisdictions(code) ON DELETE RESTRICT,
    status text NOT NULL DEFAULT 'open' CHECK (status IN ('open','done','dismissed')),
    created_by uuid NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_compliance_calendar_company ON public.compliance_calendar_entries (company_id, due_on);

-- Tenant ownership of every cross-reference and every human actor.
CREATE FUNCTION public.compliance_department_tenant_guard()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public
AS $guard$
DECLARE
    actor uuid;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Compliance records are retained; deletion is prohibited' USING ERRCODE = '42501';
    END IF;
    IF TG_OP = 'UPDATE' AND NEW.company_id <> OLD.company_id THEN
        RAISE EXCEPTION 'Company ownership is immutable' USING ERRCODE = '42501';
    END IF;
    -- to_jsonb() keeps this one function valid for tables with different columns.
    actor := coalesce(to_jsonb(NEW) ->> 'created_by', to_jsonb(NEW) ->> 'opened_by')::uuid;
    IF NOT EXISTS (SELECT 1 FROM public.users u WHERE u.id = actor AND u.company_id = NEW.company_id) THEN
        RAISE EXCEPTION 'Record author belongs to another company' USING ERRCODE = '42501';
    END IF;
    IF TG_TABLE_NAME = 'compliance_filing_packets' THEN
        IF NEW.excise_draft_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM public.compliance_excise_drafts d
             WHERE d.id = NEW.excise_draft_id AND d.company_id = NEW.company_id) THEN
            RAISE EXCEPTION 'Excise draft belongs to another company' USING ERRCODE = '42501';
        END IF;
        -- Check the deadline rule when it is assigned or changed. A packet keeps
        -- its historical deadline evidence after that rule is re-verified/retired.
        IF NEW.due_rule_id IS NOT NULL
           AND (TG_OP = 'INSERT' OR NEW.due_rule_id IS DISTINCT FROM OLD.due_rule_id)
           AND NOT EXISTS (
            SELECT 1 FROM public.compliance_rulebook_rules r
             WHERE r.id = NEW.due_rule_id AND r.company_id = NEW.company_id AND r.status = 'verified') THEN
            RAISE EXCEPTION 'Packet deadline must come from this company''s verified rule' USING ERRCODE = '42501';
        END IF;
        IF NEW.signed_by IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM public.users u WHERE u.id = NEW.signed_by AND u.company_id = NEW.company_id
               AND u.is_active IS TRUE AND u.role IN ('owner','manager')) THEN
            RAISE EXCEPTION 'Packet signer is not an authorized person of this company' USING ERRCODE = '42501';
        END IF;
    END IF;
    IF TG_TABLE_NAME = 'compliance_excise_drafts' THEN
        IF NEW.reviewed_by IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM public.users u WHERE u.id = NEW.reviewed_by AND u.company_id = NEW.company_id
               AND u.is_active IS TRUE AND u.role IN ('owner','manager')) THEN
            RAISE EXCEPTION 'Draft reviewer is not an authorized person of this company' USING ERRCODE = '42501';
        END IF;
        IF TG_OP = 'UPDATE' THEN
            IF NEW.lines <> OLD.lines OR NEW.totals <> OLD.totals OR NEW.rules_used <> OLD.rules_used
               OR NEW.blockers <> OLD.blockers
               OR NEW.grand_total_tax_due IS DISTINCT FROM OLD.grand_total_tax_due
               OR NEW.jurisdiction_code <> OLD.jurisdiction_code
               OR NEW.period_start <> OLD.period_start OR NEW.period_end <> OLD.period_end THEN
                RAISE EXCEPTION 'Excise draft figures are immutable; build a new draft' USING ERRCODE = '42501';
            END IF;
        END IF;
    END IF;
    IF TG_OP = 'UPDATE' AND to_jsonb(NEW) ? 'updated_at' THEN
        NEW := jsonb_populate_record(NEW, jsonb_build_object('updated_at', now()));
    END IF;
    RETURN NEW;
END
$guard$;

CREATE TRIGGER trg_compliance_excise_drafts_guard BEFORE INSERT OR UPDATE OR DELETE
    ON public.compliance_excise_drafts FOR EACH ROW EXECUTE FUNCTION public.compliance_department_tenant_guard();
CREATE TRIGGER trg_compliance_filing_packets_guard BEFORE INSERT OR UPDATE OR DELETE
    ON public.compliance_filing_packets FOR EACH ROW EXECUTE FUNCTION public.compliance_department_tenant_guard();
CREATE TRIGGER trg_compliance_journey_items_guard BEFORE INSERT OR UPDATE OR DELETE
    ON public.compliance_journey_items FOR EACH ROW EXECUTE FUNCTION public.compliance_department_tenant_guard();
CREATE TRIGGER trg_compliance_recalls_guard BEFORE INSERT OR UPDATE OR DELETE
    ON public.compliance_recalls FOR EACH ROW EXECUTE FUNCTION public.compliance_department_tenant_guard();
CREATE TRIGGER trg_compliance_calendar_entries_guard BEFORE INSERT OR UPDATE OR DELETE
    ON public.compliance_calendar_entries FOR EACH ROW EXECUTE FUNCTION public.compliance_department_tenant_guard();

-- Row level security: tenant tables are company-scoped; seeds readable by all tenants.
ALTER TABLE public.compliance_jurisdictions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.compliance_rulebook_rules ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.compliance_department_events ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.compliance_excise_drafts ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.compliance_filing_packets ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.compliance_journey_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.compliance_recalls ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.compliance_calendar_entries ENABLE ROW LEVEL SECURITY;

CREATE POLICY compliance_jurisdictions_read ON public.compliance_jurisdictions
    FOR SELECT TO authenticated USING (true);
CREATE POLICY compliance_rulebook_rules_tenant_read ON public.compliance_rulebook_rules
    FOR SELECT TO authenticated
    USING (company_id IS NULL OR company_id = (auth.jwt() ->> 'company_id')::uuid);
CREATE POLICY compliance_department_events_tenant_read ON public.compliance_department_events
    FOR SELECT TO authenticated USING (company_id = (auth.jwt() ->> 'company_id')::uuid);
CREATE POLICY compliance_excise_drafts_tenant_read ON public.compliance_excise_drafts
    FOR SELECT TO authenticated USING (company_id = (auth.jwt() ->> 'company_id')::uuid);
CREATE POLICY compliance_filing_packets_tenant_read ON public.compliance_filing_packets
    FOR SELECT TO authenticated USING (company_id = (auth.jwt() ->> 'company_id')::uuid);
CREATE POLICY compliance_journey_items_tenant_read ON public.compliance_journey_items
    FOR SELECT TO authenticated USING (company_id = (auth.jwt() ->> 'company_id')::uuid);
CREATE POLICY compliance_recalls_tenant_read ON public.compliance_recalls
    FOR SELECT TO authenticated USING (company_id = (auth.jwt() ->> 'company_id')::uuid);
CREATE POLICY compliance_calendar_entries_tenant_read ON public.compliance_calendar_entries
    FOR SELECT TO authenticated USING (company_id = (auth.jwt() ->> 'company_id')::uuid);

REVOKE ALL ON public.compliance_jurisdictions, public.compliance_rulebook_rules,
    public.compliance_department_events, public.compliance_excise_drafts,
    public.compliance_filing_packets, public.compliance_journey_items,
    public.compliance_recalls, public.compliance_calendar_entries
    FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT ON public.compliance_jurisdictions, public.compliance_rulebook_rules,
    public.compliance_department_events, public.compliance_excise_drafts,
    public.compliance_filing_packets, public.compliance_journey_items,
    public.compliance_recalls, public.compliance_calendar_entries TO authenticated;
-- Backend: read everything; insert history; insert/update tenant records.
-- No DELETE, no TRUNCATE for any runtime role.
GRANT SELECT ON public.compliance_jurisdictions TO service_role;
GRANT SELECT, INSERT ON public.compliance_department_events TO service_role;
GRANT SELECT, INSERT, UPDATE ON public.compliance_rulebook_rules,
    public.compliance_excise_drafts, public.compliance_filing_packets,
    public.compliance_journey_items, public.compliance_recalls,
    public.compliance_calendar_entries TO service_role;

COMMENT ON TABLE public.compliance_rulebook_rules IS
 'Rulebook. company_id NULL = shared UNVERIFIED seed. Only status=verified company rows with source_url, last_checked_at and checked_by may be used as fact.';
COMMENT ON TABLE public.compliance_excise_drafts IS
 'Excise report drafts for human review. Never filed automatically.';
COMMENT ON TABLE public.compliance_filing_packets IS
 'Review-and-sign filing preparation packets. submitted_externally only records a filing a person made themselves.';
