-- Pricing autopilot: FOB product cards, monthly law/tax/tariff review, rate
-- change follow-up, price proposals, published-price checks and QuickBooks
-- product sync.
--
-- Additive only. Tenant-scoped, RLS on, no browser grants: all access goes
-- through the API's role check and an explicit company_id filter. The SELECT
-- policies are defence in depth. No DELETE or TRUNCATE for anyone: cards are
-- archived and every other record is history.
--
-- Legal rates are NOT stored here. They live in compliance_rulebook_rules,
-- where a person confirms each one against its official link.

CREATE TABLE IF NOT EXISTS pricing_product_cards (
    company_id          UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    sku                 TEXT NOT NULL CHECK (length(btrim(sku)) BETWEEN 1 AND 120),
    name                TEXT NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 200),
    brand               TEXT NOT NULL DEFAULT '' CHECK (length(brand) <= 80),
    supplier_ref        TEXT NOT NULL DEFAULT '' CHECK (length(supplier_ref) <= 120),
    tax_class           TEXT CHECK (tax_class IS NULL OR tax_class IN
                          ('still_wine','sparkling_wine','carbonated_wine','cider','beer','spirits','non_alcoholic')),
    abv_pct             NUMERIC(6,3) CHECK (abv_pct IS NULL OR abv_pct BETWEEN 0 AND 100),
    bottle_ml           NUMERIC(10,3) CHECK (bottle_ml IS NULL OR bottle_ml BETWEEN 1 AND 100000),
    bottles_per_case    INTEGER CHECK (bottles_per_case IS NULL OR bottles_per_case BETWEEN 1 AND 1000),
    origin_country      TEXT CHECK (origin_country IS NULL OR origin_country ~ '^[A-Z]{2}$'),
    trade_agreement     BOOLEAN NOT NULL DEFAULT false,
    fob_per_case        NUMERIC(18,6) CHECK (fob_per_case IS NULL OR fob_per_case > 0),
    freight_per_case    NUMERIC(18,6) CHECK (freight_per_case IS NULL OR freight_per_case >= 0),
    other_cost_per_case NUMERIC(18,6) CHECK (other_cost_per_case IS NULL OR other_cost_per_case >= 0),
    shipment_cases      NUMERIC(18,3) CHECK (shipment_cases IS NULL OR shipment_cases > 0),
    sell_price_per_case NUMERIC(18,6) CHECK (sell_price_per_case IS NULL OR sell_price_per_case > 0),
    qb_item_id          TEXT CHECK (qb_item_id IS NULL OR length(qb_item_id) <= 64),
    qb_unit             TEXT NOT NULL DEFAULT 'case' CHECK (qb_unit IN ('case','bottle')),
    qb_last_synced      JSONB CHECK (qb_last_synced IS NULL OR jsonb_typeof(qb_last_synced) = 'object'),
    qb_synced_at        TIMESTAMPTZ,
    qb_sync_state       TEXT NOT NULL DEFAULT 'not_linked' CHECK (qb_sync_state IN
                          ('not_linked','in_sync','to_quickbooks','conflict','failed')),
    qb_sync_note        TEXT NOT NULL DEFAULT '' CHECK (length(qb_sync_note) <= 300),
    archived_at         TIMESTAMPTZ,
    updated_by          UUID REFERENCES users(id) ON DELETE SET NULL,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (company_id, sku)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_pricing_product_cards_qb_item
    ON pricing_product_cards(company_id, qb_item_id) WHERE qb_item_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS pricing_desk_settings (
    company_id                UUID PRIMARY KEY REFERENCES companies(id) ON DELETE CASCADE,
    default_freight_per_case  NUMERIC(18,6) CHECK (default_freight_per_case IS NULL OR default_freight_per_case >= 0),
    default_other_per_case    NUMERIC(18,6) CHECK (default_other_per_case IS NULL OR default_other_per_case >= 0),
    default_shipment_cases    NUMERIC(18,3) CHECK (default_shipment_cases IS NULL OR default_shipment_cases > 0),
    target_margin_pct         NUMERIC(7,4) CHECK (target_margin_pct IS NULL OR (target_margin_pct >= 0 AND target_margin_pct < 100)),
    posting_states            TEXT[] NOT NULL DEFAULT '{NY}',
    ny_posting_type           TEXT NOT NULL DEFAULT 'retail' CHECK (ny_posting_type IN ('retail','wholesale')),
    quickbooks_sync           BOOLEAN NOT NULL DEFAULT false,
    updated_by                UUID REFERENCES users(id) ON DELETE SET NULL,
    updated_at                TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- One row per company per month: proof the monthly review ran and what it saw.
CREATE TABLE IF NOT EXISTS regulatory_reviews (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id    UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    review_month  DATE NOT NULL CHECK (EXTRACT(DAY FROM review_month) = 1),
    results       JSONB NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(results) = 'array'),
    summary       JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(summary) = 'object'),
    started_by    TEXT NOT NULL DEFAULT 'schedule' CHECK (started_by IN ('schedule','person')),
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (company_id, review_month)
);

CREATE TABLE IF NOT EXISTS regulatory_rate_changes (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id        UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    rule_key          TEXT NOT NULL CHECK (rule_key ~ '^[a-z0-9_.]{3,120}$'),
    jurisdiction_code TEXT NOT NULL CHECK (length(jurisdiction_code) BETWEEN 2 AND 60),
    product_category  TEXT NOT NULL DEFAULT 'all' CHECK (length(product_category) <= 20),
    title             TEXT NOT NULL CHECK (length(btrim(title)) BETWEEN 3 AND 200),
    old_value         NUMERIC(20,6),
    new_value         NUMERIC(20,6) NOT NULL CHECK (new_value >= 0),
    value_unit        TEXT NOT NULL CHECK (length(value_unit) BETWEEN 1 AND 40),
    value_json        JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(value_json) = 'object'),
    effective_on      DATE NOT NULL,
    source_url        TEXT NOT NULL CHECK (source_url ~ '^https://[^[:space:]]+$'),
    evidence          TEXT NOT NULL DEFAULT '' CHECK (length(evidence) <= 1000),
    found_by          TEXT NOT NULL CHECK (found_by IN ('monthly_review','person')),
    status            TEXT NOT NULL DEFAULT 'needs_confirmation' CHECK (status IN
                        ('needs_confirmation','confirmed','dismissed','completed')),
    previous_rule_id  UUID,
    confirmed_rule_id UUID,
    created_by        UUID REFERENCES users(id) ON DELETE SET NULL,
    confirmed_by      UUID REFERENCES users(id) ON DELETE SET NULL,
    confirmed_at      TIMESTAMPTZ,
    dismissed_reason  TEXT NOT NULL DEFAULT '' CHECK (length(dismissed_reason) <= 1000),
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (company_id, id),
    CHECK (status NOT IN ('confirmed','completed') OR (confirmed_by IS NOT NULL AND confirmed_at IS NOT NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_rate_changes_open
    ON regulatory_rate_changes(company_id, rule_key, jurisdiction_code, product_category, new_value, effective_on)
    WHERE status = 'needs_confirmation';
CREATE INDEX IF NOT EXISTS idx_rate_changes_company_created
    ON regulatory_rate_changes(company_id, created_at DESC);

-- What each department must do about a change, and whether it was done.
CREATE TABLE IF NOT EXISTS regulatory_department_steps (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id     UUID NOT NULL,
    rate_change_id UUID NOT NULL,
    department     TEXT NOT NULL CHECK (department IN ('compliance','pricing','finance','leadership')),
    step_key       TEXT NOT NULL CHECK (step_key ~ '^[a-z_]{3,40}$'),
    instruction    TEXT NOT NULL CHECK (length(instruction) BETWEEN 3 AND 600),
    due_on         DATE NOT NULL,
    status         TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open','done','not_needed')),
    done_by        UUID REFERENCES users(id) ON DELETE SET NULL,
    done_at        TIMESTAMPTZ,
    note           TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 1000),
    last_notified_on DATE,
    escalated_on   DATE,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (company_id, rate_change_id) REFERENCES regulatory_rate_changes(company_id, id) ON DELETE CASCADE,
    UNIQUE (rate_change_id, department, step_key)
);
CREATE INDEX IF NOT EXISTS idx_regulatory_steps_open
    ON regulatory_department_steps(company_id, status, due_on);

CREATE TABLE IF NOT EXISTS price_change_proposals (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id        UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    rate_change_id    UUID,
    sku               TEXT NOT NULL CHECK (length(btrim(sku)) BETWEEN 1 AND 120),
    package_label     TEXT NOT NULL CHECK (length(btrim(package_label)) BETWEEN 1 AND 80),
    market_code       TEXT NOT NULL CHECK (length(btrim(market_code)) BETWEEN 1 AND 60),
    channel           TEXT NOT NULL CHECK (channel IN ('distributor','retail','on_premise','direct','other')),
    customer_ref      TEXT NOT NULL DEFAULT '' CHECK (length(customer_ref) <= 120),
    currency          TEXT NOT NULL DEFAULT 'USD' CHECK (currency = 'USD'),
    current_book_id   UUID,
    current_price     NUMERIC(18,6),
    current_cost      NUMERIC(18,6),
    new_cost          NUMERIC(18,6) NOT NULL CHECK (new_cost > 0),
    cost_lines        JSONB NOT NULL CHECK (jsonb_typeof(cost_lines) = 'array'),
    options           JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(options) = 'object'),
    proposed_price    NUMERIC(18,6) NOT NULL CHECK (proposed_price > 0),
    approved_price    NUMERIC(18,6) CHECK (approved_price IS NULL OR approved_price > 0),
    effective_from    DATE NOT NULL,
    reason            TEXT NOT NULL DEFAULT '' CHECK (length(reason) <= 600),
    status            TEXT NOT NULL DEFAULT 'proposed' CHECK (status IN ('proposed','approved','rejected')),
    proposed_by       UUID REFERENCES users(id) ON DELETE SET NULL,
    decided_by        UUID REFERENCES users(id) ON DELETE SET NULL,
    decided_at        TIMESTAMPTZ,
    new_book_id       UUID,
    -- Posting follow-up. 'posted' means a person recorded what was posted.
    posting_state     TEXT NOT NULL DEFAULT 'not_required' CHECK (posting_state IN
                        ('not_required','to_post','posted','mismatch')),
    posting_due_on    DATE,
    posted_price      NUMERIC(18,6),
    posted_reference  TEXT NOT NULL DEFAULT '' CHECK (length(posted_reference) <= 300),
    posted_by         UUID REFERENCES users(id) ON DELETE SET NULL,
    posted_at         TIMESTAMPTZ,
    last_notified_on  DATE,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (company_id, id),
    FOREIGN KEY (company_id, rate_change_id) REFERENCES regulatory_rate_changes(company_id, id) ON DELETE CASCADE,
    CHECK (status <> 'approved' OR (approved_price IS NOT NULL AND decided_by IS NOT NULL AND new_book_id IS NOT NULL)),
    CHECK (posting_state <> 'to_post' OR posting_due_on IS NOT NULL)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_price_proposal_open
    ON price_change_proposals(company_id, sku, package_label, market_code, channel, customer_ref, effective_from,
                              coalesce(rate_change_id, '00000000-0000-0000-0000-000000000000'::uuid))
    WHERE status = 'proposed';
CREATE INDEX IF NOT EXISTS idx_price_proposals_company
    ON price_change_proposals(company_id, status, created_at DESC);

-- Approved prices compared with where they are published. Append-only.
CREATE TABLE IF NOT EXISTS published_price_checks (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id   UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    source       TEXT NOT NULL CHECK (source IN ('quickbooks','sla_ny','sevenfifty','provi','beverage_media','other')),
    source_label TEXT NOT NULL DEFAULT '' CHECK (length(source_label) <= 80),
    price_month  DATE NOT NULL,
    results      JSONB NOT NULL CHECK (jsonb_typeof(results) = 'array'),
    summary      JSONB NOT NULL CHECK (jsonb_typeof(summary) = 'object'),
    checked_by   UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_published_price_checks
    ON published_price_checks(company_id, created_at DESC);

ALTER TABLE pricing_product_cards ENABLE ROW LEVEL SECURITY;
ALTER TABLE pricing_desk_settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE regulatory_reviews ENABLE ROW LEVEL SECURITY;
ALTER TABLE regulatory_rate_changes ENABLE ROW LEVEL SECURITY;
ALTER TABLE regulatory_department_steps ENABLE ROW LEVEL SECURITY;
ALTER TABLE price_change_proposals ENABLE ROW LEVEL SECURITY;
ALTER TABLE published_price_checks ENABLE ROW LEVEL SECURITY;

CREATE POLICY pricing_product_cards_tenant_read ON pricing_product_cards FOR SELECT TO authenticated
    USING (company_id = (auth.jwt()->>'company_id')::UUID);
CREATE POLICY pricing_desk_settings_tenant_read ON pricing_desk_settings FOR SELECT TO authenticated
    USING (company_id = (auth.jwt()->>'company_id')::UUID);
CREATE POLICY regulatory_reviews_tenant_read ON regulatory_reviews FOR SELECT TO authenticated
    USING (company_id = (auth.jwt()->>'company_id')::UUID);
CREATE POLICY regulatory_rate_changes_tenant_read ON regulatory_rate_changes FOR SELECT TO authenticated
    USING (company_id = (auth.jwt()->>'company_id')::UUID);
CREATE POLICY regulatory_department_steps_tenant_read ON regulatory_department_steps FOR SELECT TO authenticated
    USING (company_id = (auth.jwt()->>'company_id')::UUID);
CREATE POLICY price_change_proposals_tenant_read ON price_change_proposals FOR SELECT TO authenticated
    USING (company_id = (auth.jwt()->>'company_id')::UUID);
CREATE POLICY published_price_checks_tenant_read ON published_price_checks FOR SELECT TO authenticated
    USING (company_id = (auth.jwt()->>'company_id')::UUID);

REVOKE ALL ON pricing_product_cards, pricing_desk_settings, regulatory_reviews, regulatory_rate_changes,
    regulatory_department_steps, price_change_proposals, published_price_checks
    FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT, INSERT, UPDATE ON pricing_product_cards, pricing_desk_settings, regulatory_reviews,
    regulatory_rate_changes, regulatory_department_steps, price_change_proposals TO service_role;
GRANT SELECT, INSERT ON published_price_checks TO service_role;

-- The only writer of the price book. One transaction: record the cost, add the
-- approved price, end the old one, close the proposal. The price book's own
-- rule that the proposer and the approver are two people still applies.
CREATE OR REPLACE FUNCTION approve_price_change(
    p_company_id UUID, p_proposal_id UUID, p_actor UUID, p_price NUMERIC
) RETURNS JSONB
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $approve$
DECLARE
    v_prop price_change_proposals%ROWTYPE;
    v_change regulatory_rate_changes%ROWTYPE;
    v_snapshot UUID;
    v_book UUID;
    v_revision INTEGER;
    v_ends DATE;
    v_line JSONB;
BEGIN
    IF p_price IS NULL OR p_price::TEXT = 'NaN' OR p_price <= 0 OR p_price <> round(p_price, 6) THEN
        RAISE EXCEPTION 'invalid approved price' USING ERRCODE = '22023';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM users WHERE id = p_actor AND company_id = p_company_id
                     AND is_active IS TRUE AND role IN ('owner','manager','pricing_billbacks')) THEN
        RAISE EXCEPTION 'not allowed to approve prices' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO v_prop FROM price_change_proposals
     WHERE company_id = p_company_id AND id = p_proposal_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'proposal not found' USING ERRCODE = 'P0002';
    END IF;
    IF v_prop.status <> 'proposed' THEN
        RAISE EXCEPTION 'proposal already decided' USING ERRCODE = '55000';
    END IF;
    IF v_prop.rate_change_id IS NOT NULL THEN
        SELECT * INTO v_change FROM regulatory_rate_changes
         WHERE company_id = p_company_id AND id = v_prop.rate_change_id;
        IF v_change.status NOT IN ('confirmed','completed') THEN
            RAISE EXCEPTION 'rate change is not confirmed' USING ERRCODE = '55000';
        END IF;
    END IF;
    IF v_prop.proposed_by IS NULL OR v_prop.proposed_by = p_actor THEN
        RAISE EXCEPTION 'a second person must approve' USING ERRCODE = '42501';
    END IF;

    INSERT INTO pricing_cost_snapshots(company_id, sku, shipment_ref, currency, accepted_cases, cost_as_of,
                                       expected_storage_days, source_revision, evidence_status)
    VALUES (p_company_id, v_prop.sku, 'fob-calculator', 'USD', 1, current_date, 0,
            v_prop.id::TEXT, 'provisional')
    RETURNING id INTO v_snapshot;
    FOR v_line IN SELECT * FROM jsonb_array_elements(v_prop.cost_lines) LOOP
        INSERT INTO pricing_cost_lines(company_id, cost_snapshot_id, expense_line_ref, component, cost_per_case,
                                       source_document_ref, source_revision, allocation_basis, observation_status)
        VALUES (p_company_id, v_snapshot, v_line->>'component', v_line->>'component',
                (v_line->>'amount')::NUMERIC, 'price-proposal:' || v_prop.id::TEXT, '1',
                'direct_per_case', 'provisional');
    END LOOP;

    SELECT coalesce(max(revision), 0) + 1 INTO v_revision FROM pricing_price_book
     WHERE company_id = p_company_id AND sku = v_prop.sku AND package_label = v_prop.package_label
       AND market_code = v_prop.market_code AND channel = v_prop.channel
       AND customer_ref = v_prop.customer_ref AND effective_from = v_prop.effective_from;

    -- The price before it ends the day before; another that starts the same day
    -- is retired; an approved price that starts later stays.
    UPDATE pricing_price_book SET status = 'retired'
     WHERE company_id = p_company_id AND sku = v_prop.sku AND package_label = v_prop.package_label
       AND market_code = v_prop.market_code AND channel = v_prop.channel
       AND customer_ref = v_prop.customer_ref AND status = 'approved'
       AND effective_from = v_prop.effective_from;
    SELECT min(effective_from) - 1 INTO v_ends FROM pricing_price_book
     WHERE company_id = p_company_id AND sku = v_prop.sku AND package_label = v_prop.package_label
       AND market_code = v_prop.market_code AND channel = v_prop.channel
       AND customer_ref = v_prop.customer_ref AND status = 'approved'
       AND effective_from > v_prop.effective_from;
    UPDATE pricing_price_book SET effective_to = v_prop.effective_from - 1
     WHERE company_id = p_company_id AND sku = v_prop.sku AND package_label = v_prop.package_label
       AND market_code = v_prop.market_code AND channel = v_prop.channel
       AND customer_ref = v_prop.customer_ref AND status = 'approved'
       AND effective_from < v_prop.effective_from
       AND (effective_to IS NULL OR effective_to >= v_prop.effective_from);

    INSERT INTO pricing_price_book(company_id, sku, package_label, market_code, channel, customer_ref, currency,
                                   list_price_per_case, effective_from, effective_to, revision, status, cost_snapshot_id,
                                   evidence_ref, created_by, approved_by, approved_at)
    VALUES (p_company_id, v_prop.sku, v_prop.package_label, v_prop.market_code, v_prop.channel,
            v_prop.customer_ref, 'USD', p_price, v_prop.effective_from, v_ends, v_revision, 'approved', v_snapshot,
            'price-proposal:' || v_prop.id::TEXT, v_prop.proposed_by, p_actor, now())
    RETURNING id INTO v_book;

    UPDATE price_change_proposals
       SET status = 'approved', approved_price = p_price, decided_by = p_actor, decided_at = now(),
           new_book_id = v_book, updated_at = now()
     WHERE company_id = p_company_id AND id = v_prop.id;

    INSERT INTO audit_events(company_id, user_id, event_type, action_class, capability, path_used,
                             entity_type, entity_id, description, after_snapshot)
    VALUES (p_company_id, p_actor, 'price_change_approved', 'commit', 'pricing.approve', 'api',
            'price_change_proposals', v_prop.id::TEXT, 'Price change approved',
            jsonb_build_object('price_book_id', v_book, 'price_per_case', p_price,
                               'previous_price_per_case', v_prop.current_price));

    RETURN jsonb_build_object('price_book_id', v_book, 'cost_snapshot_id', v_snapshot, 'price', p_price);
END
$approve$;
REVOKE ALL ON FUNCTION approve_price_change(UUID, UUID, UUID, NUMERIC) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION approve_price_change(UUID, UUID, UUID, NUMERIC) TO service_role;
