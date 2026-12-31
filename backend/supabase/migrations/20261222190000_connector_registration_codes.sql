-- One-time registration codes for the QuickBooks Desktop helper.
--
-- The desktop app's Rust side asks for a code with the signed-in owner's or
-- manager's session, starts the helper with it, and the helper redeems it once
-- at POST /api/connectors/register-with-code for its connector token. The
-- code never reaches the webview.
--
-- Only a SHA-256 digest of each code is stored. A code belongs to one company
-- and the person who asked for it, expires after a few minutes, and works
-- once (redeemed_at is set by a conditional update). Asking for a new code
-- revokes that person's earlier unused codes.
--
-- Backend-only table: RLS is on with no client policy, and anon/authenticated
-- hold no privileges at all (so no TRUNCATE either). Additive; touches no
-- existing table. NOT applied to any database by this change.

CREATE TABLE IF NOT EXISTS public.connector_registration_codes (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id      uuid NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    issued_by       uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    connector_type  text NOT NULL CHECK (connector_type IN ('qb_desktop')),
    code_digest     text NOT NULL UNIQUE CHECK (code_digest ~ '^sha256:[0-9a-f]{64}$'),
    created_at      timestamptz NOT NULL DEFAULT now(),
    expires_at      timestamptz NOT NULL,
    redeemed_at     timestamptz,
    revoked_at      timestamptz,
    registration_id uuid REFERENCES public.connector_registrations(id) ON DELETE SET NULL,
    CHECK (expires_at > created_at AND expires_at <= created_at + interval '1 hour'),
    CHECK (redeemed_at IS NULL OR revoked_at IS NULL)
);

-- Rate-limit lookups (codes issued per company recently) and revocation of a
-- person's open codes.
CREATE INDEX IF NOT EXISTS idx_connector_registration_codes_company_created
    ON public.connector_registration_codes (company_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_connector_registration_codes_open
    ON public.connector_registration_codes (company_id, issued_by)
    WHERE redeemed_at IS NULL AND revoked_at IS NULL;

ALTER TABLE public.connector_registration_codes ENABLE ROW LEVEL SECURITY;
-- No browser-client policy: this is a privileged backend-owned table.

REVOKE ALL ON TABLE public.connector_registration_codes FROM PUBLIC, anon, authenticated;
GRANT SELECT, INSERT, UPDATE ON TABLE public.connector_registration_codes TO service_role;

COMMENT ON TABLE public.connector_registration_codes IS
    'Short-lived, single-use, hashed codes that let the QuickBooks Desktop helper '
    'register once. Backend-only; see app/services/connector_registration_codes.py.';
