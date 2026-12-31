-- Sales team, order desk and customer service (workstream: sales ops).
-- Required by: backend/app/api/sales_ops/*.py
--
-- Tenant isolation: every table has RLS enabled and a company_id policy keyed
-- on the authenticated JWT. Browser/PostgREST roles (anon, authenticated) get
-- NO table grants, so all access goes through the FastAPI server, which takes
-- company_id only from the verified user token. No TRUNCATE for anyone but the
-- owner. Money columns are exact NUMERIC.

-- ── Sales contests ───────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.sales_contests (
    id            uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id    uuid        NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    name          text        NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 120),
    metric        text        NOT NULL CHECK (metric IN (
                      'revenue','cases','gross_margin','accounts_sold','new_accounts','reactivations')),
    period_start  date        NOT NULL,
    period_end    date        NOT NULL,
    brands        text[]      NOT NULL DEFAULT '{}',
    participants  text[]      NOT NULL,
    payout_rule   jsonb       NOT NULL,
    status        text        NOT NULL DEFAULT 'active' CHECK (status IN ('active','closed','cancelled')),
    created_by    uuid        REFERENCES public.users(id) ON DELETE SET NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_sales_contests_period CHECK (period_end >= period_start),
    UNIQUE (company_id, id)
);
CREATE INDEX IF NOT EXISTS idx_sales_contests_company ON public.sales_contests (company_id, period_end DESC);

-- Payout records are proposals until a different person with approval rights
-- approves them. Recording a payout never moves money.
CREATE TABLE IF NOT EXISTS public.sales_contest_payouts (
    id            uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id    uuid        NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    contest_id    uuid        NOT NULL,
    participant   text        NOT NULL CHECK (length(participant) BETWEEN 6 AND 80),
    amount        numeric(14,2) NOT NULL CHECK (amount >= 0),
    currency      text        NOT NULL DEFAULT 'USD' CHECK (currency ~ '^[A-Z]{3}$'),
    metric_value  text        NOT NULL DEFAULT '',
    basis         text        NOT NULL DEFAULT '',
    status        text        NOT NULL DEFAULT 'pending_approval'
                      CHECK (status IN ('pending_approval','approved','rejected')),
    requested_by  uuid        NOT NULL REFERENCES public.users(id),
    approved_by   uuid        REFERENCES public.users(id),
    decided_at    timestamptz,
    created_at    timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (company_id, contest_id) REFERENCES public.sales_contests(company_id, id) ON DELETE CASCADE,
    UNIQUE (company_id, contest_id, participant),
    -- Dual control: a decided payout names a decider who is not the requester.
    CONSTRAINT ck_sales_payout_decider CHECK (
        status = 'pending_approval'
        OR (approved_by IS NOT NULL AND approved_by <> requested_by AND decided_at IS NOT NULL)
    )
);
CREATE INDEX IF NOT EXISTS idx_sales_payouts_contest ON public.sales_contest_payouts (company_id, contest_id);

-- ── Order queue ──────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.order_queue (
    id              uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id      uuid        NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    source          text        NOT NULL CHECK (source IN ('email','phone','rep','shopify','manual')),
    source_ref      text        NOT NULL CHECK (length(source_ref) BETWEEN 1 AND 150),
    account_ref     text        NOT NULL DEFAULT '' CHECK (length(account_ref) <= 150),
    account_name    text        NOT NULL DEFAULT '' CHECK (length(account_name) <= 150),
    ship_state      text        NOT NULL DEFAULT '' CHECK (ship_state = '' OR ship_state ~ '^[A-Z]{2}$'),
    requested_date  date,
    delivery_date   date,
    delivery_zone   text        NOT NULL DEFAULT '' CHECK (length(delivery_zone) <= 60),
    delivery_address text       NOT NULL DEFAULT '' CHECK (length(delivery_address) <= 300),
    lat             numeric(9,6) CHECK (lat IS NULL OR lat BETWEEN -90 AND 90),
    lng             numeric(9,6) CHECK (lng IS NULL OR lng BETWEEN -180 AND 180),
    lines           jsonb       NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(lines) = 'array'),
    notes           text        NOT NULL DEFAULT '' CHECK (length(notes) <= 1000),
    -- Untrusted external text (e.g. email body), kept for display only.
    raw_excerpt     text        NOT NULL DEFAULT '' CHECK (length(raw_excerpt) <= 2000),
    intake_warnings jsonb       NOT NULL DEFAULT '[]'::jsonb,
    status          text        NOT NULL DEFAULT 'new' CHECK (status IN (
                        'needs_review','new','checked','on_hold','approved','scheduled',
                        'shipped','delivered','cancelled')),
    hold_reason     text        NOT NULL DEFAULT '' CHECK (length(hold_reason) <= 300),
    check_result    jsonb,
    checked_at      timestamptz,
    assigned_rep_id uuid        REFERENCES public.users(id) ON DELETE SET NULL,
    created_by      uuid        REFERENCES public.users(id) ON DELETE SET NULL,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    -- One queue entry per source message/order: re-imports are idempotent.
    CONSTRAINT uq_order_queue_source UNIQUE (company_id, source, source_ref)
);
CREATE INDEX IF NOT EXISTS idx_order_queue_status ON public.order_queue (company_id, status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_order_queue_rep ON public.order_queue (company_id, assigned_rep_id);

-- ── Customer (retailer) licences used by the pre-ship check ─────────────────
CREATE TABLE IF NOT EXISTS public.customer_licenses (
    id              uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id      uuid        NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    account_ref     text        NOT NULL CHECK (length(account_ref) BETWEEN 1 AND 150),
    state_code      text        NOT NULL CHECK (state_code ~ '^[A-Z]{2}$'),
    license_number  text        NOT NULL CHECK (length(btrim(license_number)) BETWEEN 1 AND 60),
    license_type    text        NOT NULL DEFAULT '' CHECK (length(license_type) <= 60),
    expiration_date date,
    status          text        NOT NULL DEFAULT 'active' CHECK (status IN ('active','expired','suspended','revoked')),
    verified_by     uuid        REFERENCES public.users(id) ON DELETE SET NULL,
    updated_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (company_id, account_ref, state_code, license_number)
);
CREATE INDEX IF NOT EXISTS idx_customer_licenses_account ON public.customer_licenses (company_id, account_ref);

-- ── Saved delivery plans ─────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.delivery_plans (
    id             uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id     uuid        NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    delivery_date  date        NOT NULL,
    zone           text        NOT NULL CHECK (length(zone) BETWEEN 1 AND 60),
    stops          jsonb       NOT NULL CHECK (jsonb_typeof(stops) = 'array'),
    unrouted       jsonb       NOT NULL DEFAULT '[]'::jsonb,
    total_km       numeric(10,2) NOT NULL CHECK (total_km >= 0),
    method         text        NOT NULL,
    created_by     uuid        REFERENCES public.users(id) ON DELETE SET NULL,
    created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_delivery_plans_date ON public.delivery_plans (company_id, delivery_date DESC);

-- ── Logged returns (input to returns analytics; no stock/credit posting) ────
CREATE TABLE IF NOT EXISTS public.sales_return_records (
    id             uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id     uuid        NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    return_ref     text        NOT NULL CHECK (length(return_ref) BETWEEN 1 AND 150),
    account_ref    text        NOT NULL CHECK (length(account_ref) BETWEEN 1 AND 150),
    account_name   text        NOT NULL DEFAULT '' CHECK (length(account_name) <= 150),
    sku            text        NOT NULL CHECK (length(sku) BETWEEN 1 AND 120),
    lot_code       text        NOT NULL DEFAULT '' CHECK (length(lot_code) <= 120),
    cases          numeric(14,3) NOT NULL CHECK (cases > 0),
    credit_amount  numeric(14,2) CHECK (credit_amount IS NULL OR credit_amount >= 0),
    reason         text        NOT NULL DEFAULT '' CHECK (length(reason) <= 1500),
    reason_code    text        NOT NULL DEFAULT '' CHECK (length(reason_code) <= 40),
    return_date    date        NOT NULL,
    rep_id         uuid        REFERENCES public.users(id) ON DELETE SET NULL,
    created_by     uuid        REFERENCES public.users(id) ON DELETE SET NULL,
    created_at     timestamptz NOT NULL DEFAULT now(),
    UNIQUE (company_id, return_ref)
);
CREATE INDEX IF NOT EXISTS idx_sales_returns_date ON public.sales_return_records (company_id, return_date DESC);

-- ── RLS, policies and grants (all six tables) ───────────────────────────────
ALTER TABLE public.sales_contests         ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.sales_contest_payouts  ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.order_queue            ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.customer_licenses      ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.delivery_plans         ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.sales_return_records   ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS company_isolation ON public.sales_contests;
CREATE POLICY company_isolation ON public.sales_contests FOR ALL TO authenticated
    USING (company_id = (auth.jwt() ->> 'company_id')::uuid)
    WITH CHECK (company_id = (auth.jwt() ->> 'company_id')::uuid);
DROP POLICY IF EXISTS company_isolation ON public.sales_contest_payouts;
CREATE POLICY company_isolation ON public.sales_contest_payouts FOR ALL TO authenticated
    USING (company_id = (auth.jwt() ->> 'company_id')::uuid)
    WITH CHECK (company_id = (auth.jwt() ->> 'company_id')::uuid);
DROP POLICY IF EXISTS company_isolation ON public.order_queue;
CREATE POLICY company_isolation ON public.order_queue FOR ALL TO authenticated
    USING (company_id = (auth.jwt() ->> 'company_id')::uuid)
    WITH CHECK (company_id = (auth.jwt() ->> 'company_id')::uuid);
DROP POLICY IF EXISTS company_isolation ON public.customer_licenses;
CREATE POLICY company_isolation ON public.customer_licenses FOR ALL TO authenticated
    USING (company_id = (auth.jwt() ->> 'company_id')::uuid)
    WITH CHECK (company_id = (auth.jwt() ->> 'company_id')::uuid);
DROP POLICY IF EXISTS company_isolation ON public.delivery_plans;
CREATE POLICY company_isolation ON public.delivery_plans FOR ALL TO authenticated
    USING (company_id = (auth.jwt() ->> 'company_id')::uuid)
    WITH CHECK (company_id = (auth.jwt() ->> 'company_id')::uuid);
DROP POLICY IF EXISTS company_isolation ON public.sales_return_records;
CREATE POLICY company_isolation ON public.sales_return_records FOR ALL TO authenticated
    USING (company_id = (auth.jwt() ->> 'company_id')::uuid)
    WITH CHECK (company_id = (auth.jwt() ->> 'company_id')::uuid);

REVOKE ALL ON TABLE public.sales_contests, public.sales_contest_payouts, public.order_queue,
    public.customer_licenses, public.delivery_plans, public.sales_return_records
    FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT, INSERT, UPDATE ON TABLE public.sales_contests, public.sales_contest_payouts,
    public.order_queue, public.customer_licenses, public.delivery_plans, public.sales_return_records
    TO service_role;
