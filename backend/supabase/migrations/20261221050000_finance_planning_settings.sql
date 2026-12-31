-- Finance planning settings per company: confirmed currency, low-cash alert
-- threshold, brand P&L cost-allocation model and AP vendor categories.
-- Read-only finance views use these values; no QuickBooks data is stored here.

CREATE TABLE IF NOT EXISTS public.finance_planning_settings (
    company_id uuid PRIMARY KEY REFERENCES public.companies(id) ON DELETE CASCADE,
    currency text CHECK (currency IS NULL OR currency ~ '^[A-Z]{3}$'),
    low_cash_threshold numeric(18,2) CHECK (
        low_cash_threshold IS NULL OR low_cash_threshold BETWEEN -999999999999.99 AND 999999999999.99
    ),
    allocation_model jsonb NOT NULL DEFAULT '{"cost_pools": []}'::jsonb
        CHECK (jsonb_typeof(allocation_model) = 'object'),
    vendor_categories jsonb NOT NULL DEFAULT '{}'::jsonb
        CHECK (jsonb_typeof(vendor_categories) = 'object'),
    updated_by uuid REFERENCES public.users(id) ON DELETE SET NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE public.finance_planning_settings ENABLE ROW LEVEL SECURITY;

-- Authenticated sessions may only read their own company's row; all writes go
-- through the FastAPI service (owner/manager check) with the service role.
REVOKE ALL ON public.finance_planning_settings FROM PUBLIC, anon, authenticated;
GRANT SELECT ON public.finance_planning_settings TO authenticated;
GRANT SELECT, INSERT, UPDATE ON public.finance_planning_settings TO service_role;

CREATE POLICY finance_planning_settings_tenant_read ON public.finance_planning_settings
    FOR SELECT TO authenticated
    USING (company_id = (auth.jwt() ->> 'company_id')::uuid);

COMMENT ON TABLE public.finance_planning_settings IS
'Per-company finance planning settings (currency, low-cash threshold, brand cost allocation model, AP vendor categories). Tenant-isolated by RLS; written only by the API service role.';
