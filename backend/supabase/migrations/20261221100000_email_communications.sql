-- Email & communications workstream: triage results, sender rules, attachment
-- extraction drafts and meeting-note follow-ups.
--
-- Server-only tables. Email content is sensitive, so browser roles get no
-- grants; the API reads and writes with the service role and enforces the
-- caller's JWT company_id and role. RLS is enabled with a company_id policy as
-- defense in depth. No DELETE or TRUNCATE for any API role: rows leave only
-- with their company (ON DELETE CASCADE). Nothing here sends email or posts to
-- another module; outbound email stays in public.drafts + the durable gateway.

CREATE TABLE IF NOT EXISTS public.email_triage (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id          uuid NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    provider            text NOT NULL CHECK (provider IN ('gmail','outlook','manual')),
    provider_message_id text NOT NULL CHECK (length(btrim(provider_message_id)) BETWEEN 1 AND 255),
    thread_id           text CHECK (thread_id IS NULL OR length(thread_id) <= 255),
    from_name           text NOT NULL DEFAULT '' CHECK (length(from_name) <= 200),
    from_email          text NOT NULL DEFAULT '' CHECK (length(from_email) <= 320),
    subject             text NOT NULL DEFAULT '' CHECK (length(subject) <= 998),
    snippet             text NOT NULL DEFAULT '' CHECK (length(snippet) <= 1000),
    received_at         text CHECK (received_at IS NULL OR length(received_at) <= 64),
    attachment_names    jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(attachment_names) = 'array'),
    language            text NOT NULL DEFAULT 'unknown' CHECK (language IN ('en','es','unknown')),
    category            text NOT NULL CHECK (category IN (
        'supplier_update','order','shipping_broker','compliance','customer_problem','other')),
    confidence          numeric(4,3) NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
    method              text NOT NULL CHECK (method IN (
        'sender_rule','domain_rule','keyword_rule','ai','none','user')),
    signals             jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(signals) = 'array'),
    priority            text NOT NULL CHECK (priority IN ('high','medium','low')),
    matters             boolean NOT NULL,
    suggested_action    jsonb NOT NULL CHECK (jsonb_typeof(suggested_action) = 'object'),
    status              text NOT NULL DEFAULT 'open' CHECK (status IN ('open','done','dismissed')),
    reviewed_by         uuid,
    reviewed_at         timestamptz,
    created_at          timestamptz NOT NULL DEFAULT now(),
    UNIQUE (company_id, provider, provider_message_id),
    UNIQUE (company_id, id)
);
CREATE INDEX IF NOT EXISTS idx_email_triage_company_open
    ON public.email_triage (company_id, status, matters, created_at DESC);

CREATE TABLE IF NOT EXISTS public.email_sender_rules (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id  uuid NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    match_type  text NOT NULL CHECK (match_type IN ('domain','address')),
    match_value text NOT NULL CHECK (length(btrim(match_value)) BETWEEN 3 AND 320
                                     AND match_value = lower(match_value)),
    category    text NOT NULL CHECK (category IN (
        'supplier_update','order','shipping_broker','compliance','customer_problem','other')),
    created_by  uuid,
    created_at  timestamptz NOT NULL DEFAULT now(),
    UNIQUE (company_id, match_type, match_value)
);

CREATE TABLE IF NOT EXISTS public.email_attachment_extractions (
    id                        uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id                uuid NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    triage_id                 uuid,
    filename                  text NOT NULL CHECK (length(btrim(filename)) BETWEEN 1 AND 255),
    content_sha256            text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    file_type                 text NOT NULL CHECK (file_type IN ('pdf','spreadsheet','csv')),
    doc_kind                  text NOT NULL CHECK (doc_kind IN (
        'invoice','packing_list','bill_of_lading','price_list','depletion_report','unknown')),
    classification_confidence numeric(4,3) NOT NULL CHECK (classification_confidence BETWEEN 0 AND 1),
    route_module              text NOT NULL CHECK (route_module IN ('cost_check','order_queue','receiving','none')),
    fields                    jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(fields) = 'object'),
    provenance                jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(provenance) = 'object'),
    items                     jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(items) = 'array'),
    warnings                  jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(warnings) = 'array'),
    status                    text NOT NULL DEFAULT 'pending_review'
                              CHECK (status IN ('pending_review','accepted','rejected')),
    created_by                uuid,
    reviewed_by               uuid,
    reviewed_at               timestamptz,
    created_at                timestamptz NOT NULL DEFAULT now(),
    -- A triage link can only point at the same company's email.
    FOREIGN KEY (company_id, triage_id) REFERENCES public.email_triage (company_id, id) ON DELETE CASCADE,
    CHECK ((status = 'pending_review') = (reviewed_by IS NULL))
);
CREATE INDEX IF NOT EXISTS idx_email_extractions_company_status
    ON public.email_attachment_extractions (company_id, status, route_module, created_at DESC);

-- Named email_followups (not tasks/team_tasks) to avoid colliding with the
-- separate team task system.
CREATE TABLE IF NOT EXISTS public.email_followups (
    id                uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id        uuid NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    source_kind       text NOT NULL CHECK (source_kind IN ('meeting_notes','email')),
    source_title      text NOT NULL DEFAULT '' CHECK (length(source_title) <= 200),
    triage_id         uuid,
    title             text NOT NULL CHECK (length(btrim(title)) BETWEEN 1 AND 500),
    owner_name        text CHECK (owner_name IS NULL OR length(owner_name) <= 120),
    due_date          date,
    status            text NOT NULL DEFAULT 'open' CHECK (status IN ('open','done','dismissed')),
    extraction_method text NOT NULL CHECK (extraction_method IN ('rules','ai','user')),
    provenance        jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(provenance) = 'object'),
    created_by        uuid,
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (company_id, triage_id) REFERENCES public.email_triage (company_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_email_followups_company_status
    ON public.email_followups (company_id, status, due_date);

ALTER TABLE public.email_triage                 ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.email_sender_rules           ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.email_attachment_extractions ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.email_followups              ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS email_triage_tenant ON public.email_triage;
CREATE POLICY email_triage_tenant ON public.email_triage
    USING (company_id = (auth.jwt() ->> 'company_id')::uuid)
    WITH CHECK (company_id = (auth.jwt() ->> 'company_id')::uuid);
DROP POLICY IF EXISTS email_sender_rules_tenant ON public.email_sender_rules;
CREATE POLICY email_sender_rules_tenant ON public.email_sender_rules
    USING (company_id = (auth.jwt() ->> 'company_id')::uuid)
    WITH CHECK (company_id = (auth.jwt() ->> 'company_id')::uuid);
DROP POLICY IF EXISTS email_extractions_tenant ON public.email_attachment_extractions;
CREATE POLICY email_extractions_tenant ON public.email_attachment_extractions
    USING (company_id = (auth.jwt() ->> 'company_id')::uuid)
    WITH CHECK (company_id = (auth.jwt() ->> 'company_id')::uuid);
DROP POLICY IF EXISTS email_followups_tenant ON public.email_followups;
CREATE POLICY email_followups_tenant ON public.email_followups
    USING (company_id = (auth.jwt() ->> 'company_id')::uuid)
    WITH CHECK (company_id = (auth.jwt() ->> 'company_id')::uuid);

REVOKE ALL ON public.email_triage, public.email_sender_rules,
              public.email_attachment_extractions, public.email_followups
    FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT, INSERT, UPDATE ON public.email_triage, public.email_sender_rules,
              public.email_attachment_extractions, public.email_followups
    TO service_role;
-- Sender rules are user settings; the API may remove one the user deletes.
GRANT DELETE ON public.email_sender_rules TO service_role;
