-- New orders to our suppliers: typed in shorthand, matched to the supplier and
-- products, then (after the owner or a manager approves) entered in QuickBooks
-- as a purchase order that asks for the supplier's proforma, and followed up.
-- Starts switched off. Additive only.
BEGIN;

CREATE TABLE IF NOT EXISTS public.supplier_order_settings (
    company_id     uuid        PRIMARY KEY REFERENCES public.companies(id) ON DELETE CASCADE,
    send_on        boolean     NOT NULL DEFAULT false,
    proforma_days  integer     NOT NULL DEFAULT 5 CHECK (proforma_days BETWEEN 1 AND 60),
    updated_by     uuid        REFERENCES public.users(id) ON DELETE SET NULL,
    updated_at     timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS public.supplier_orders (
    id            uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id    uuid        NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    source_ref    text        NOT NULL CHECK (length(source_ref) BETWEEN 8 AND 100),
    typed_text    text        NOT NULL DEFAULT '' CHECK (length(typed_text) <= 6000),
    asked         jsonb       NOT NULL CHECK (jsonb_typeof(asked) = 'object'),
    choices       jsonb       NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(choices) = 'object'),
    result        jsonb,
    status        text        NOT NULL DEFAULT 'review'
                              CHECK (status IN ('review','sending','failed','sent','received','cancelled')),
    -- Exactly what was approved. A second try repeats this and nothing else.
    approved      jsonb,
    approved_by   uuid        REFERENCES public.users(id) ON DELETE SET NULL,
    started_at    timestamptz,
    vendor_id     text        CHECK (length(vendor_id) <= 40),
    supplier      text        CHECK (length(supplier) <= 200),
    sent_to       text        CHECK (length(sent_to) <= 320),
    qb_po_id      text        CHECK (length(qb_po_id) <= 40),
    qb_po_number  text        CHECK (length(qb_po_number) <= 40),
    qb_note       text        NOT NULL DEFAULT '' CHECK (length(qb_note) <= 300),
    sent_on       date,
    expected_by   date,
    received_on   date,
    reminded_at   timestamptz,
    reminders     integer     NOT NULL DEFAULT 0 CHECK (reminders BETWEEN 0 AND 100),
    created_by    uuid        REFERENCES public.users(id) ON DELETE SET NULL,
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (company_id, source_ref),
    CONSTRAINT ck_supplier_orders_approved CHECK (status NOT IN ('sending','failed','sent','received') OR approved IS NOT NULL),
    CONSTRAINT ck_supplier_orders_sent CHECK (status NOT IN ('sent','received')
        OR (qb_po_id IS NOT NULL AND sent_to IS NOT NULL AND sent_on IS NOT NULL AND expected_by IS NOT NULL)),
    CONSTRAINT ck_supplier_orders_received CHECK (status <> 'received' OR received_on IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS idx_supplier_orders_open ON public.supplier_orders (company_id, status, created_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS supplier_orders_one_purchase_order
    ON public.supplier_orders (company_id, qb_po_id) WHERE qb_po_id IS NOT NULL;

DO $access$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['supplier_order_settings','supplier_orders'] LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('REVOKE ALL ON public.%I FROM PUBLIC, anon, authenticated, service_role', t);
        EXECUTE format('GRANT SELECT, INSERT, UPDATE ON public.%I TO service_role', t);
    END LOOP;
END
$access$;
COMMIT;
