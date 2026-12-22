-- Alert delivery channels: per-user channel preferences, consented contact
-- points (SMS / WhatsApp / Telegram), verification codes and an idempotent
-- delivery log.
--
-- Scope: INTERNAL alerts to a company's own users only. No customer contact
-- data lives here. Every outside channel stays off until its config flag
-- (SMS_ALERTS_ENABLED, WHATSAPP_ALERTS_ENABLED, TELEGRAM_ALERTS_ENABLED,
-- EMAIL_ALERTS_ENABLED) is switched on by an operator.
--
-- Consent model mirrors lola_employee_whatsapp_connections
-- (20261114041719_lola_whatsapp_consent_and_ownership): explicit consent
-- timestamp, explicit revocation timestamp, an "active" CHECK that requires
-- consent + verification and no revocation, and writes only through the
-- service-role backend, which scopes every query by company_id AND user_id.
-- That table models an employee's own WhatsApp Business number for reading
-- conversations; alert delivery is a separate purpose, so it gets its own
-- table instead of overloading the ownership record.

CREATE TABLE IF NOT EXISTS public.alert_channel_preferences (
    company_id uuid NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    language text NOT NULL DEFAULT 'en' CHECK (language IN ('en', 'es')),
    urgent_channels text[] NOT NULL DEFAULT ARRAY['push', 'email']::text[],
    routine_channels text[] NOT NULL DEFAULT ARRAY['push']::text[],
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (company_id, user_id),
    CONSTRAINT alert_pref_urgent_known CHECK (
        urgent_channels <@ ARRAY['push', 'email', 'sms', 'whatsapp', 'telegram']::text[]
    ),
    CONSTRAINT alert_pref_routine_known CHECK (
        routine_channels <@ ARRAY['push', 'email', 'sms', 'whatsapp', 'telegram']::text[]
    )
);

CREATE TABLE IF NOT EXISTS public.alert_contact_points (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    channel text NOT NULL CHECK (channel IN ('sms', 'whatsapp', 'telegram')),
    provider text NOT NULL CHECK (provider IN ('twilio', 'meta', 'telegram')),
    -- E.164 phone number (sms / whatsapp) or Telegram private chat id.
    address text NOT NULL CHECK (length(address) BETWEEN 1 AND 64),
    status text NOT NULL DEFAULT 'pending_verification'
        CHECK (status IN ('pending_verification', 'active', 'revoked')),
    consent_text_version text NOT NULL,
    consent_requested_at timestamptz,
    consented_at timestamptz,
    verified_at timestamptz,
    revoked_at timestamptz,
    revoked_via text CHECK (revoked_via IS NULL OR revoked_via IN
        ('user', 'inbound_stop', 'provider_opt_out', 'replaced')),
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (company_id, user_id, channel),
    CONSTRAINT alert_contact_active_requires_consent CHECK (
        status <> 'active' OR (
            consented_at IS NOT NULL
            AND verified_at IS NOT NULL
            AND revoked_at IS NULL
        )
    )
);

CREATE INDEX IF NOT EXISTS idx_alert_contact_points_address
    ON public.alert_contact_points (channel, address);

CREATE TABLE IF NOT EXISTS public.alert_verification_codes (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    channel text NOT NULL CHECK (channel IN ('sms', 'whatsapp', 'telegram')),
    purpose text NOT NULL CHECK (purpose IN ('verify_phone', 'telegram_link')),
    -- Keyed HMAC of the code; the plain code is never stored.
    code_hash text NOT NULL,
    address text,
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    expires_at timestamptz NOT NULL,
    consumed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_alert_verification_codes_owner
    ON public.alert_verification_codes (company_id, user_id, purpose, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_alert_verification_codes_hash
    ON public.alert_verification_codes (code_hash);

CREATE TABLE IF NOT EXISTS public.alert_deliveries (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    channel text NOT NULL CHECK (channel IN ('push', 'email', 'sms', 'whatsapp', 'telegram')),
    alert_type text NOT NULL CHECK (length(alert_type) BETWEEN 1 AND 80),
    severity text NOT NULL CHECK (severity IN ('urgent', 'routine')),
    idempotency_key text NOT NULL CHECK (length(idempotency_key) BETWEEN 1 AND 200),
    status text NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'sent', 'failed', 'rate_limited')),
    attempts integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    provider text,
    provider_message_id text,
    error_code text,
    sent_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT now(),
    created_at timestamptz NOT NULL DEFAULT now(),
    -- One delivery per user, channel and alert: retries reuse the same row.
    UNIQUE (company_id, user_id, channel, idempotency_key)
);

CREATE INDEX IF NOT EXISTS idx_alert_deliveries_rate
    ON public.alert_deliveries (company_id, user_id, channel, created_at DESC);

-- Tenant isolation. The backend uses the service role and filters by
-- company_id + user_id in code. Signed-in users may only READ their own rows
-- of their own company; nothing is writable from the client.
ALTER TABLE public.alert_channel_preferences ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.alert_contact_points ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.alert_verification_codes ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.alert_deliveries ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.alert_channel_preferences FROM PUBLIC, anon, authenticated;
REVOKE ALL ON public.alert_contact_points FROM PUBLIC, anon, authenticated;
REVOKE ALL ON public.alert_verification_codes FROM PUBLIC, anon, authenticated;
REVOKE ALL ON public.alert_deliveries FROM PUBLIC, anon, authenticated;

CREATE POLICY alert_channel_preferences_own_read ON public.alert_channel_preferences
    FOR SELECT TO authenticated
    USING (company_id = (auth.jwt() ->> 'company_id')::uuid
           AND user_id = (auth.jwt() ->> 'sub')::uuid);
CREATE POLICY alert_contact_points_own_read ON public.alert_contact_points
    FOR SELECT TO authenticated
    USING (company_id = (auth.jwt() ->> 'company_id')::uuid
           AND user_id = (auth.jwt() ->> 'sub')::uuid);
CREATE POLICY alert_deliveries_own_read ON public.alert_deliveries
    FOR SELECT TO authenticated
    USING (company_id = (auth.jwt() ->> 'company_id')::uuid
           AND user_id = (auth.jwt() ->> 'sub')::uuid);
-- alert_verification_codes: no client policy and no client grant at all.

GRANT SELECT ON public.alert_channel_preferences TO authenticated;
GRANT SELECT ON public.alert_contact_points TO authenticated;
GRANT SELECT ON public.alert_deliveries TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON public.alert_channel_preferences TO service_role;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.alert_contact_points TO service_role;
GRANT SELECT, INSERT, UPDATE, DELETE ON public.alert_verification_codes TO service_role;
GRANT SELECT, INSERT, UPDATE ON public.alert_deliveries TO service_role;
