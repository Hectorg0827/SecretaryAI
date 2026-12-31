-- Bill backs that arrive by email: read, matched to the supplier through the
-- product, completed with their documents, and (after a person approves)
-- entered in QuickBooks as an invoice to the supplier and sent with the files.
-- Everything starts switched off. Additive only.
BEGIN;

CREATE TABLE IF NOT EXISTS public.bill_back_settings (
    company_id      uuid        PRIMARY KEY REFERENCES public.companies(id) ON DELETE CASCADE,
    read_email      boolean     NOT NULL DEFAULT false,
    send_on         boolean     NOT NULL DEFAULT false,
    qb_account_id   text        CHECK (length(qb_account_id) <= 40),
    qb_account_name text        CHECK (length(qb_account_name) <= 160),
    qb_item_id      text        CHECK (length(qb_item_id) <= 40),
    updated_by      uuid        REFERENCES public.users(id) ON DELETE SET NULL,
    updated_at      timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.bill_back_requests (
    id              uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id      uuid        NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    source          text        NOT NULL CHECK (source IN ('email','typed')),
    source_ref      text        NOT NULL CHECK (length(source_ref) BETWEEN 1 AND 200),
    sender_name     text        NOT NULL DEFAULT '' CHECK (length(sender_name) <= 160),
    sender_email    text        NOT NULL DEFAULT '' CHECK (length(sender_email) <= 320),
    subject         text        NOT NULL DEFAULT '' CHECK (length(subject) <= 300),
    thread_id       text        NOT NULL DEFAULT '' CHECK (length(thread_id) <= 300),
    raw_excerpt     text        NOT NULL DEFAULT '' CHECK (length(raw_excerpt) <= 4000),
    asked           jsonb       NOT NULL CHECK (jsonb_typeof(asked) = 'object'),
    choices         jsonb       NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(choices) = 'object'),
    result          jsonb,
    warnings        jsonb       NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(warnings) = 'array'),
    status          text        NOT NULL DEFAULT 'review' CHECK (status IN ('review','waiting','billed','cancelled')),
    documents_asked_at timestamptz,
    created_by      uuid        REFERENCES public.users(id) ON DELETE SET NULL,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (company_id, source, source_ref),
    UNIQUE (company_id, id)
);
CREATE INDEX IF NOT EXISTS idx_bill_back_requests_open ON public.bill_back_requests (company_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS public.bill_back_documents (
    id           uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id   uuid        NOT NULL,
    request_id   uuid        NOT NULL,
    file_name    text        NOT NULL CHECK (length(btrim(file_name)) BETWEEN 1 AND 200),
    mime         text        NOT NULL CHECK (length(mime) <= 120),
    size_bytes   integer     NOT NULL CHECK (size_bytes BETWEEN 1 AND 8388608),
    sha256       text        NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    kind         text        NOT NULL DEFAULT 'other' CHECK (kind IN ('request','account_list','invoice_list','photos','signed_form','other')),
    storage_key  text        NOT NULL CHECK (length(storage_key) <= 300),
    -- When one request bills several suppliers: the supplier that may receive
    -- this file, '*' for all of them, '' for nobody yet.
    goes_to      text        NOT NULL DEFAULT '' CHECK (length(goes_to) <= 120),
    created_at   timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (company_id, request_id) REFERENCES public.bill_back_requests(company_id, id) ON DELETE CASCADE,
    UNIQUE (request_id, sha256)
);
CREATE INDEX IF NOT EXISTS idx_bill_back_documents_hash ON public.bill_back_documents (company_id, sha256);

ALTER TABLE public.bill_back_claims
    ADD COLUMN IF NOT EXISTS request_id        uuid,
    ADD COLUMN IF NOT EXISTS qb_state          text NOT NULL DEFAULT 'none',
    ADD COLUMN IF NOT EXISTS qb_note           text NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS qb_started_at     timestamptz,
    ADD COLUMN IF NOT EXISTS qb_invoice_id     text,
    ADD COLUMN IF NOT EXISTS qb_invoice_number text,
    ADD COLUMN IF NOT EXISTS qb_files          jsonb NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS qb_sent_to        text,
    ADD COLUMN IF NOT EXISTS approved_by       uuid REFERENCES public.users(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS reminded_at       timestamptz,
    ADD COLUMN IF NOT EXISTS reminders         integer NOT NULL DEFAULT 0;
ALTER TABLE public.supplier_arrangements ADD COLUMN IF NOT EXISTS qb_customer_id text;

DO $checks$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_bill_back_claims_qb_state'
                   AND conrelid = 'public.bill_back_claims'::regclass) THEN
        ALTER TABLE public.bill_back_claims ADD CONSTRAINT ck_bill_back_claims_qb_state
            CHECK (qb_state IN ('none','sending','sent','failed') AND (qb_state <> 'sent' OR qb_invoice_id IS NOT NULL));
        ALTER TABLE public.bill_back_claims ADD CONSTRAINT ck_bill_back_claims_qb_text
            CHECK (length(qb_note) <= 300 AND length(qb_sent_to) <= 320 AND reminders BETWEEN 0 AND 100);
        ALTER TABLE public.bill_back_claims ADD CONSTRAINT fk_bill_back_claims_request
            FOREIGN KEY (company_id, request_id) REFERENCES public.bill_back_requests(company_id, id);
    END IF;
    -- Private storage for the documents (absent only in the disposable test database).
    IF to_regclass('storage.buckets') IS NOT NULL THEN
        EXECUTE $b$INSERT INTO storage.buckets (id, name, public, file_size_limit)
                   VALUES ('bill-back-documents', 'bill-back-documents', false, 8388608) ON CONFLICT (id) DO NOTHING$b$;
    END IF;
END
$checks$;
-- One request bills each supplier once, and one QuickBooks invoice belongs to one bill back.
CREATE UNIQUE INDEX IF NOT EXISTS bill_back_claims_one_per_request
    ON public.bill_back_claims (company_id, request_id, lower(btrim(supplier_ref))) WHERE request_id IS NOT NULL AND status <> 'cancelled';
CREATE UNIQUE INDEX IF NOT EXISTS bill_back_claims_one_invoice
    ON public.bill_back_claims (company_id, qb_invoice_id) WHERE qb_invoice_id IS NOT NULL;

DO $access$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['bill_back_settings','bill_back_requests','bill_back_documents'] LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS company_isolation ON public.%I', t);
        EXECUTE format('CREATE POLICY company_isolation ON public.%I FOR ALL TO authenticated
            USING (company_id = (auth.jwt() ->> ''company_id'')::uuid) WITH CHECK (company_id = (auth.jwt() ->> ''company_id'')::uuid)', t);
        EXECUTE format('REVOKE ALL ON public.%I FROM PUBLIC, anon, authenticated, service_role', t);
        EXECUTE format('GRANT SELECT, INSERT, UPDATE ON public.%I TO service_role', t);
    END LOOP;
END
$access$;
GRANT UPDATE (qb_state, qb_note, qb_started_at, qb_invoice_id, qb_invoice_number, qb_files, qb_sent_to, approved_by, reminded_at, reminders)
    ON public.bill_back_claims TO service_role;
COMMIT;
