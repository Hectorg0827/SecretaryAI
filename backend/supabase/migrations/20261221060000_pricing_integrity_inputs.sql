-- Pricing integrity, health report and state price builder inputs.
-- Additive only. No price, QuickBooks or provider writes; prices stay drafts.
-- Every rate below is entered by the company (with a source note). Lion BI
-- never supplies legal tax rates or mandated markups.
-- Access: server-side only (service_role) after a current-role check in
-- FastAPI that always filters by the authenticated company_id. RLS is on and
-- a tenant-read policy exists; no browser (anon/authenticated) grants.

CREATE TABLE IF NOT EXISTS pricing_integrity_settings (
    company_id UUID PRIMARY KEY REFERENCES companies(id) ON DELETE CASCADE,
    invoice_quantity_unit TEXT CHECK (invoice_quantity_unit IN ('case','bottle')),
    invoice_currency TEXT CHECK (invoice_currency ~ '^[A-Z]{3}$'),
    under_price_tolerance_pct NUMERIC(7,4) NOT NULL DEFAULT 0.5
        CHECK (under_price_tolerance_pct >= 0 AND under_price_tolerance_pct < 100),
    stale_deal_days INTEGER NOT NULL DEFAULT 180 CHECK (stale_deal_days BETWEEN 1 AND 3660),
    default_market_code TEXT NOT NULL DEFAULT '' CHECK (length(default_market_code) <= 60),
    default_channel TEXT NOT NULL DEFAULT '' CHECK (default_channel IN
        ('','distributor','retail','on_premise','direct','other')),
    updated_by UUID REFERENCES users(id),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS pricing_special_prices (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    customer_ref TEXT NOT NULL CHECK (length(btrim(customer_ref)) BETWEEN 1 AND 120),
    customer_name TEXT NOT NULL DEFAULT '' CHECK (length(customer_name) <= 200),
    sku TEXT NOT NULL CHECK (length(btrim(sku)) BETWEEN 1 AND 120),
    currency TEXT NOT NULL DEFAULT 'USD' CHECK (currency ~ '^[A-Z]{3}$'),
    special_price_per_case NUMERIC(18,6) NOT NULL CHECK (special_price_per_case >= 0),
    starts_on DATE NOT NULL,
    ends_on DATE,
    sales_rep TEXT NOT NULL DEFAULT '' CHECK (length(sales_rep) <= 80),
    reason TEXT NOT NULL DEFAULT '' CHECK (length(reason) <= 500),
    evidence_ref TEXT NOT NULL DEFAULT '' CHECK (length(evidence_ref) <= 160),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','ended')),
    created_by UUID REFERENCES users(id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    ended_by UUID REFERENCES users(id),
    ended_at TIMESTAMPTZ,
    UNIQUE (company_id, id),
    CHECK (ends_on IS NULL OR ends_on >= starts_on),
    CHECK ((status = 'ended') = (ended_at IS NOT NULL))
);

CREATE TABLE IF NOT EXISTS pricing_sku_profiles (
    company_id UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    sku TEXT NOT NULL CHECK (length(btrim(sku)) BETWEEN 1 AND 120),
    bottles_per_case INTEGER CHECK (bottles_per_case BETWEEN 1 AND 1000),
    bottle_size_ml INTEGER CHECK (bottle_size_ml BETWEEN 1 AND 100000),
    annual_volume_cases NUMERIC(18,3) CHECK (annual_volume_cases >= 0),
    updated_by UUID REFERENCES users(id),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (company_id, sku)
);

CREATE TABLE IF NOT EXISTS pricing_state_inputs (
    company_id UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    state_code TEXT NOT NULL CHECK (state_code ~ '^[A-Z]{2}$'),
    importer_margin_pct NUMERIC(7,4) CHECK (importer_margin_pct >= 0 AND importer_margin_pct < 100),
    state_excise_per_case NUMERIC(18,6) CHECK (state_excise_per_case >= 0),
    wholesaler_markup_pct NUMERIC(9,4) CHECK (wholesaler_markup_pct >= 0 AND wholesaler_markup_pct <= 1000),
    retailer_markup_pct NUMERIC(9,4) CHECK (retailer_markup_pct >= 0 AND retailer_markup_pct <= 1000),
    sales_tax_pct NUMERIC(7,4) CHECK (sales_tax_pct >= 0 AND sales_tax_pct < 100),
    source_note TEXT NOT NULL DEFAULT '' CHECK (length(source_note) <= 300),
    updated_by UUID REFERENCES users(id),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (company_id, state_code)
);

CREATE TABLE IF NOT EXISTS pricing_health_reports (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    report_month DATE NOT NULL CHECK (EXTRACT(DAY FROM report_month) = 1),
    payload JSONB NOT NULL,
    generated_by TEXT NOT NULL DEFAULT 'scheduler' CHECK (length(generated_by) <= 60),
    generated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (company_id, report_month)
);

CREATE INDEX IF NOT EXISTS idx_pricing_special_prices_lookup
    ON pricing_special_prices(company_id, customer_ref, sku, starts_on DESC);
CREATE INDEX IF NOT EXISTS idx_pricing_special_prices_created_by ON pricing_special_prices(created_by);
CREATE INDEX IF NOT EXISTS idx_pricing_special_prices_ended_by ON pricing_special_prices(ended_by);
CREATE INDEX IF NOT EXISTS idx_pricing_integrity_settings_updated_by ON pricing_integrity_settings(updated_by);
CREATE INDEX IF NOT EXISTS idx_pricing_sku_profiles_updated_by ON pricing_sku_profiles(updated_by);
CREATE INDEX IF NOT EXISTS idx_pricing_state_inputs_updated_by ON pricing_state_inputs(updated_by);
CREATE INDEX IF NOT EXISTS idx_pricing_health_reports_month
    ON pricing_health_reports(company_id, report_month DESC);

ALTER TABLE pricing_integrity_settings ENABLE ROW LEVEL SECURITY;
ALTER TABLE pricing_special_prices ENABLE ROW LEVEL SECURITY;
ALTER TABLE pricing_sku_profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE pricing_state_inputs ENABLE ROW LEVEL SECURITY;
ALTER TABLE pricing_health_reports ENABLE ROW LEVEL SECURITY;

CREATE POLICY pricing_integrity_settings_tenant_read ON pricing_integrity_settings FOR SELECT
    USING (company_id = (auth.jwt()->>'company_id')::UUID);
CREATE POLICY pricing_special_prices_tenant_read ON pricing_special_prices FOR SELECT
    USING (company_id = (auth.jwt()->>'company_id')::UUID);
CREATE POLICY pricing_sku_profiles_tenant_read ON pricing_sku_profiles FOR SELECT
    USING (company_id = (auth.jwt()->>'company_id')::UUID);
CREATE POLICY pricing_state_inputs_tenant_read ON pricing_state_inputs FOR SELECT
    USING (company_id = (auth.jwt()->>'company_id')::UUID);
CREATE POLICY pricing_health_reports_tenant_read ON pricing_health_reports FOR SELECT
    USING (company_id = (auth.jwt()->>'company_id')::UUID);

-- Pricing data is confidential: no browser grants, no DELETE, no TRUNCATE.
REVOKE ALL ON pricing_integrity_settings, pricing_special_prices, pricing_sku_profiles,
    pricing_state_inputs, pricing_health_reports
    FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT, INSERT, UPDATE ON pricing_integrity_settings, pricing_special_prices,
    pricing_sku_profiles, pricing_state_inputs, pricing_health_reports
    TO service_role;
