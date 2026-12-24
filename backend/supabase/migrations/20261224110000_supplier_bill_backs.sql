-- Lion BI: supplier bill backs.
-- Additive only. Tenant-scoped, RLS on, no browser grants: access goes through
-- the API's role check and an explicit company_id filter.
--
-- supplier_arrangements: how each supplier settles (credit or check), what it
--   pays, the claim deadline, the proof it wants and who to contact. Unknown
--   values stay NULL so Lola can ask; nothing is assumed.
-- bill_back_claims: one claim with the arrangement and the invoices behind it
--   as they were on the day it was made.
-- bill_back_settlements: money or credit received; append-only.
-- settle_bill_back_claim(): the only writer of settlements.

CREATE TABLE IF NOT EXISTS supplier_arrangements (
    company_id          UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    supplier_ref        TEXT NOT NULL CHECK (length(btrim(supplier_ref)) BETWEEN 1 AND 120),
    settlement_method   TEXT CHECK (settlement_method IN ('credit','check')),
    pays_basis          TEXT CHECK (pays_basis IN ('promotion_share','per_case','percent_of_sales')),
    pays_rate           NUMERIC(14,4) CHECK (pays_rate > 0),
    claim_deadline_days INTEGER CHECK (claim_deadline_days BETWEEN 1 AND 730),
    usual_pay_days      INTEGER CHECK (usual_pay_days BETWEEN 1 AND 365),
    proof_required      TEXT[] NOT NULL DEFAULT '{}'
                          CHECK (proof_required <@ ARRAY['account_list','invoice_list','photos','signed_form']),
    contact_name        TEXT CHECK (length(contact_name) <= 120),
    contact_email       TEXT CHECK (length(contact_email) <= 254),
    notes               TEXT CHECK (length(notes) <= 1000),
    no_bill_backs       BOOLEAN NOT NULL DEFAULT false,
    updated_by          UUID REFERENCES users(id) ON DELETE SET NULL,
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (company_id, supplier_ref),
    CHECK (pays_basis IS NULL OR pays_basis = 'per_case' OR pays_rate IS NULL OR pays_rate <= 100)
);
CREATE UNIQUE INDEX IF NOT EXISTS supplier_arrangements_one_per_name
    ON supplier_arrangements(company_id, lower(btrim(supplier_ref)));

CREATE TABLE IF NOT EXISTS bill_back_claims (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id        UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    claim_number      TEXT NOT NULL CHECK (claim_number ~ '^BB-[0-9A-F]{8}$'),
    supplier_ref      TEXT NOT NULL CHECK (length(btrim(supplier_ref)) BETWEEN 1 AND 120),
    promotion_id      UUID,
    title             TEXT NOT NULL CHECK (length(btrim(title)) BETWEEN 1 AND 160),
    period_start      DATE NOT NULL,
    period_end        DATE NOT NULL,
    settlement_method TEXT NOT NULL CHECK (settlement_method IN ('credit','check')),
    terms             JSONB NOT NULL CHECK (jsonb_typeof(terms) = 'object'),
    evidence          JSONB NOT NULL CHECK (jsonb_typeof(evidence) = 'array'),
    cases             NUMERIC(14,4) NOT NULL,
    claimed_amount    NUMERIC(14,2) NOT NULL CHECK (claimed_amount > 0),
    approved_amount   NUMERIC(14,2) CHECK (approved_amount >= 0),
    received_amount   NUMERIC(14,2) NOT NULL DEFAULT 0 CHECK (received_amount >= 0),
    status            TEXT NOT NULL DEFAULT 'draft'
                        CHECK (status IN ('draft','sent','approved','disputed','part_paid','paid','short_paid','cancelled')),
    claim_by          DATE,
    sent_on           DATE,
    expected_by       DATE,
    status_note       TEXT NOT NULL DEFAULT '' CHECK (length(status_note) <= 1000),
    created_by        UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (period_end >= period_start AND period_end - period_start <= 366),
    CHECK (status = 'draft' OR status = 'cancelled' OR sent_on IS NOT NULL),
    UNIQUE (company_id, claim_number),
    UNIQUE (company_id, id),
    FOREIGN KEY (company_id, promotion_id) REFERENCES brand_promotions(company_id, id)
);
-- A promotion is billed once. Cancel the first claim to make another.
CREATE UNIQUE INDEX IF NOT EXISTS bill_back_claims_one_per_promotion
    ON bill_back_claims(company_id, promotion_id) WHERE promotion_id IS NOT NULL AND status <> 'cancelled';
CREATE INDEX IF NOT EXISTS idx_bill_back_claims_company
    ON bill_back_claims(company_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS bill_back_settlements (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id    UUID NOT NULL,
    claim_id      UUID NOT NULL,
    method        TEXT NOT NULL CHECK (method IN ('credit','check')),
    amount        NUMERIC(14,2) NOT NULL CHECK (amount > 0),
    reference     TEXT NOT NULL CHECK (length(btrim(reference)) BETWEEN 1 AND 120),
    source_id     TEXT CHECK (length(source_id) <= 120),
    received_on   DATE NOT NULL,
    recorded_by   UUID REFERENCES users(id) ON DELETE SET NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (company_id, claim_id) REFERENCES bill_back_claims(company_id, id) ON DELETE CASCADE
);
-- The same QuickBooks credit or check is never counted twice on one claim.
CREATE UNIQUE INDEX IF NOT EXISTS bill_back_settlements_once
    ON bill_back_settlements(company_id, claim_id, method, lower(btrim(reference)));
CREATE INDEX IF NOT EXISTS idx_bill_back_settlements_source
    ON bill_back_settlements(company_id, method, source_id) WHERE source_id IS NOT NULL;

CREATE OR REPLACE FUNCTION settle_bill_back_claim(
    p_company_id UUID, p_claim_id UUID, p_actor UUID, p_method TEXT, p_amount NUMERIC,
    p_reference TEXT, p_received_on DATE, p_final BOOLEAN, p_source_id TEXT DEFAULT NULL,
    p_source_total NUMERIC DEFAULT NULL
) RETURNS JSONB
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp AS $fn$
DECLARE
    c bill_back_claims%ROWTYPE;
    due NUMERIC(14,2);
    total NUMERIC(14,2);
    used NUMERIC(14,2);
    next_status TEXT;
BEGIN
    IF p_final IS NULL OR p_amount IS NULL OR p_amount <> round(p_amount, 2) THEN
        RAISE EXCEPTION 'BILL_BACK_INVALID' USING ERRCODE = '22023';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM users WHERE id = p_actor AND company_id = p_company_id AND is_active) THEN
        RAISE EXCEPTION 'BILL_BACK_ACTOR' USING ERRCODE = '42501';
    END IF;
    SELECT * INTO c FROM bill_back_claims WHERE company_id = p_company_id AND id = p_claim_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'BILL_BACK_NOT_FOUND' USING ERRCODE = 'P0002';
    END IF;
    IF c.status NOT IN ('sent','approved','disputed','part_paid','short_paid') THEN
        RAISE EXCEPTION 'BILL_BACK_NOT_OPEN' USING ERRCODE = '55000';
    END IF;
    due := COALESCE(c.approved_amount, c.claimed_amount);
    total := c.received_amount + p_amount;
    IF total > c.claimed_amount THEN
        RAISE EXCEPTION 'BILL_BACK_TOO_MUCH' USING ERRCODE = '22003';
    END IF;
    -- One credit or check can cover several claims, but never for more than it
    -- is worth. The lock makes two people using it at once wait for each other.
    IF p_source_id IS NOT NULL THEN
        IF p_source_total IS NULL OR p_source_total <= 0 THEN
            RAISE EXCEPTION 'BILL_BACK_INVALID' USING ERRCODE = '22023';
        END IF;
        PERFORM pg_advisory_xact_lock(hashtextextended(p_company_id::TEXT || ':' || p_method || ':' || p_source_id, 0));
        SELECT COALESCE(sum(amount), 0) INTO used FROM bill_back_settlements
            WHERE company_id = p_company_id AND method = p_method AND source_id = p_source_id;
        IF used + p_amount > p_source_total THEN
            RAISE EXCEPTION 'BILL_BACK_SOURCE_USED' USING ERRCODE = '22003';
        END IF;
    END IF;
    INSERT INTO bill_back_settlements(company_id, claim_id, method, amount, reference, source_id, received_on, recorded_by)
        VALUES (p_company_id, p_claim_id, p_method, p_amount, btrim(p_reference), p_source_id, p_received_on, p_actor);
    next_status := CASE WHEN total >= c.claimed_amount THEN 'paid'
                        WHEN p_final OR total >= due THEN 'short_paid'
                        ELSE 'part_paid' END;
    UPDATE bill_back_claims SET received_amount = total, status = next_status, updated_at = now()
        WHERE company_id = p_company_id AND id = p_claim_id;
    INSERT INTO audit_events(company_id, user_id, event_type, action_class, capability, path_used,
                             entity_type, entity_id, description, after_snapshot)
    VALUES (p_company_id, p_actor, 'bill_back_settled', 'commit', 'bill_backs', 'api',
            'bill_back_claims', p_claim_id::TEXT, 'Bill back payment recorded',
            jsonb_build_object('method', p_method, 'amount', p_amount, 'status', next_status));
    RETURN jsonb_build_object('status', next_status, 'received_amount', total::text);
END $fn$;

ALTER TABLE supplier_arrangements ENABLE ROW LEVEL SECURITY;
ALTER TABLE bill_back_claims ENABLE ROW LEVEL SECURITY;
ALTER TABLE bill_back_settlements ENABLE ROW LEVEL SECURITY;
CREATE POLICY supplier_arrangements_tenant_read ON supplier_arrangements FOR SELECT TO authenticated
    USING (company_id = (auth.jwt()->>'company_id')::UUID);
CREATE POLICY bill_back_claims_tenant_read ON bill_back_claims FOR SELECT TO authenticated
    USING (company_id = (auth.jwt()->>'company_id')::UUID);
CREATE POLICY bill_back_settlements_tenant_read ON bill_back_settlements FOR SELECT TO authenticated
    USING (company_id = (auth.jwt()->>'company_id')::UUID);

REVOKE ALL ON supplier_arrangements, bill_back_claims, bill_back_settlements
    FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT, INSERT, UPDATE ON supplier_arrangements TO service_role;
GRANT SELECT, INSERT ON bill_back_claims TO service_role;
-- What was claimed and why cannot be rewritten afterwards.
GRANT UPDATE (status, status_note, sent_on, expected_by, approved_amount, updated_at) ON bill_back_claims TO service_role;
GRANT SELECT ON bill_back_settlements TO service_role;
REVOKE ALL ON FUNCTION settle_bill_back_claim(UUID, UUID, UUID, TEXT, NUMERIC, TEXT, DATE, BOOLEAN, TEXT, NUMERIC)
    FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION settle_bill_back_claim(UUID, UUID, UUID, TEXT, NUMERIC, TEXT, DATE, BOOLEAN, TEXT, NUMERIC) TO service_role;
