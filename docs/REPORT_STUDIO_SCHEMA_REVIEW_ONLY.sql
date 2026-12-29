-- REVIEW ONLY: do not apply to shared or production databases without approved
-- migration-root reconciliation and explicit environment-scoped authorization.
-- Trusted operator provisions source evidence outside the application.
CREATE TABLE public.report_source_grants (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id uuid NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
  user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
  lion_role text NOT NULL,
  dataset text NOT NULL CHECK (dataset IN ('sales','inventory','customers','receivables','payables','profitability','inventory_movement','inventory_valuation')),
  provider text NOT NULL CHECK (provider = 'qbo'),
  provider_environment text NOT NULL CHECK (provider_environment IN ('sandbox','production')),
  provider_identity text NOT NULL,
  connection_stamp timestamptz NOT NULL,
  scope text NOT NULL CHECK (scope IN ('company','customers','items','vendors')),
  entity_ids jsonb NOT NULL CHECK (jsonb_typeof(entity_ids) = 'array'),
  fields jsonb NOT NULL CHECK (jsonb_typeof(fields) = 'array'),
  currency text,
  single_currency_verified boolean NOT NULL DEFAULT false,
  stock_unit_basis_verified boolean NOT NULL DEFAULT false, -- Verified all-customer billed and stock quantity unit basis.
  cost_basis_verified boolean NOT NULL DEFAULT false, -- Independent current purchase-cost/UoM attestation.
  evidence_ref text NOT NULL CHECK (length(evidence_ref) BETWEEN 1 AND 300),
  verified_by text NOT NULL CHECK (length(verified_by) BETWEEN 1 AND 200),
  verified_at timestamptz NOT NULL,
  expires_at timestamptz NOT NULL CHECK (expires_at > verified_at AND expires_at <= verified_at + interval '24 hours'),
  revoked_at timestamptz,
  UNIQUE(company_id,user_id,dataset)
);
ALTER TABLE public.report_source_grants ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.report_source_grants FROM PUBLIC, anon, authenticated;
REVOKE ALL ON public.report_source_grants FROM service_role;
GRANT SELECT ON public.report_source_grants TO service_role;
-- No authenticated policy and no service-role write permission: provisioning
-- requires an independently authorized operator and an audited evidence workflow.
CREATE TABLE public.personal_report_definitions (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id uuid NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
  user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
  name text NOT NULL CHECK (length(name) BETWEEN 1 AND 100),
  definition jsonb NOT NULL CHECK (jsonb_typeof(definition) = 'object'),
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX personal_report_definitions_owner ON public.personal_report_definitions(company_id,user_id);
ALTER TABLE public.personal_report_definitions ENABLE ROW LEVEL SECURITY;
CREATE POLICY personal_report_own ON public.personal_report_definitions
  FOR SELECT TO authenticated USING (
    company_id::text = auth.jwt()->>'company_id' AND user_id::text = auth.jwt()->>'sub'
  );
REVOKE ALL ON public.personal_report_definitions FROM PUBLIC, anon, authenticated;
-- Use server-only CRUD; RLS additionally prevents a direct cross-user read.
REVOKE ALL ON public.personal_report_definitions FROM service_role;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.personal_report_definitions TO service_role;
DO $permissions$
BEGIN
 IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'secretary_runtime') THEN
  REVOKE ALL ON public.report_source_grants, public.personal_report_definitions FROM secretary_runtime;
  GRANT SELECT ON public.report_source_grants TO secretary_runtime;
  GRANT SELECT, INSERT, UPDATE, DELETE ON public.personal_report_definitions TO secretary_runtime;
 END IF;
END $permissions$;
REVOKE TRUNCATE ON public.report_source_grants, public.personal_report_definitions FROM PUBLIC, anon, authenticated, service_role;
