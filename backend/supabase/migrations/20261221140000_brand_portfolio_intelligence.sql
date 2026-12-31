-- Lion BI: brand, portfolio and purchasing intelligence records.
-- Additive only. Tenant-scoped, RLS on, no browser grants: all access goes
-- through the API's role check and an explicit company_id filter. The SELECT
-- policies are defence in depth should a read grant ever be added.
--
-- brand_promotions: promotions and depletion allowances, measured against
--   QuickBooks sales (lift, incremental profit, ROI). Money is NUMERIC.
-- supplier_profiles: the lead time a supplier promised, for on-time scoring.
-- customer_channel_assignments: on/off-premise etc. per QuickBooks customer
--   (QuickBooks has no channel field), for channel strategy.
-- brand_evaluations: saved accept/develop/pass evaluations of new brands.

CREATE TABLE IF NOT EXISTS brand_promotions (
    id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id         UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    name               TEXT NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 120),
    brand              TEXT CHECK (brand IS NULL OR length(btrim(brand)) BETWEEN 1 AND 80),
    item_ids           TEXT[] NOT NULL DEFAULT '{}' CHECK (cardinality(item_ids) <= 200),
    kind               TEXT NOT NULL CHECK (kind IN
                         ('price_discount','depletion_allowance','display','sampling','advertising','other')),
    start_date         DATE NOT NULL,
    end_date           DATE NOT NULL,
    allowance_per_case NUMERIC(14,4) NOT NULL DEFAULT 0 CHECK (allowance_per_case >= 0),
    fixed_cost         NUMERIC(14,2) NOT NULL DEFAULT 0 CHECK (fixed_cost >= 0),
    currency           TEXT NOT NULL DEFAULT 'USD' CHECK (currency = 'USD'),
    supplier_funded    BOOLEAN NOT NULL DEFAULT false,
    supplier_ref       TEXT CHECK (supplier_ref IS NULL OR length(btrim(supplier_ref)) BETWEEN 1 AND 120),
    notes              TEXT CHECK (notes IS NULL OR length(notes) <= 1000),
    status             TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','cancelled')),
    created_by         UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (end_date >= start_date AND end_date - start_date <= 366),
    CHECK (brand IS NOT NULL OR cardinality(item_ids) > 0),
    UNIQUE (company_id, id)
);
CREATE INDEX IF NOT EXISTS idx_brand_promotions_company_dates
    ON brand_promotions(company_id, start_date DESC);

CREATE TABLE IF NOT EXISTS supplier_profiles (
    company_id          UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    supplier_ref        TEXT NOT NULL CHECK (length(btrim(supplier_ref)) BETWEEN 1 AND 120),
    promised_lead_days  INTEGER CHECK (promised_lead_days IS NULL OR promised_lead_days BETWEEN 1 AND 365),
    updated_by          UUID REFERENCES users(id) ON DELETE SET NULL,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (company_id, supplier_ref)
);

CREATE TABLE IF NOT EXISTS customer_channel_assignments (
    company_id   UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    customer_id  TEXT NOT NULL CHECK (length(customer_id) BETWEEN 1 AND 64),
    channel      TEXT CHECK (channel IS NULL OR channel IN
                   ('on_premise','off_premise','chain','distributor','direct','other')),
    updated_by   UUID REFERENCES users(id) ON DELETE SET NULL,
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (company_id, customer_id)
);

CREATE TABLE IF NOT EXISTS brand_evaluations (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id     UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    candidate_name TEXT NOT NULL CHECK (length(btrim(candidate_name)) BETWEEN 1 AND 120),
    supplier_ref   TEXT CHECK (supplier_ref IS NULL OR length(btrim(supplier_ref)) BETWEEN 1 AND 120),
    decision       TEXT NOT NULL CHECK (decision IN ('accept','develop','pass')),
    total_score    NUMERIC(6,2) NOT NULL CHECK (total_score BETWEEN 0 AND 100),
    inputs         JSONB NOT NULL CHECK (jsonb_typeof(inputs) = 'object'),
    result         JSONB NOT NULL CHECK (jsonb_typeof(result) = 'object'),
    created_by     UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_brand_evaluations_company_created
    ON brand_evaluations(company_id, created_at DESC);

ALTER TABLE brand_promotions ENABLE ROW LEVEL SECURITY;
ALTER TABLE supplier_profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE customer_channel_assignments ENABLE ROW LEVEL SECURITY;
ALTER TABLE brand_evaluations ENABLE ROW LEVEL SECURITY;

CREATE POLICY brand_promotions_tenant_read ON brand_promotions FOR SELECT TO authenticated
    USING (company_id = (auth.jwt()->>'company_id')::UUID);
CREATE POLICY supplier_profiles_tenant_read ON supplier_profiles FOR SELECT TO authenticated
    USING (company_id = (auth.jwt()->>'company_id')::UUID);
CREATE POLICY customer_channels_tenant_read ON customer_channel_assignments FOR SELECT TO authenticated
    USING (company_id = (auth.jwt()->>'company_id')::UUID);
CREATE POLICY brand_evaluations_tenant_read ON brand_evaluations FOR SELECT TO authenticated
    USING (company_id = (auth.jwt()->>'company_id')::UUID);

REVOKE ALL ON brand_promotions, supplier_profiles, customer_channel_assignments, brand_evaluations
    FROM PUBLIC, anon, authenticated, service_role;
-- No DELETE or TRUNCATE for the server: promotions are cancelled, profile and
-- channel values are cleared to NULL, evaluations are an append-only record.
GRANT SELECT, INSERT, UPDATE ON brand_promotions, supplier_profiles, customer_channel_assignments
    TO service_role;
GRANT SELECT, INSERT ON brand_evaluations TO service_role;
