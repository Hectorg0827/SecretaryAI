-- Lion BI's own copy of QuickBooks Online sales, so sales pages need not wait for QuickBooks.
-- See docs/sales-copy.md. This file only makes empty tables: nothing fills or reads them yet.
-- Server only. Additive: no existing table changes. Safe to run twice.
--
-- sales_copy has one row per company. Every saved document and payment hangs
-- from it, for one QuickBooks company (realm), so deleting that row erases the
-- whole copy and a late write has nothing to attach to.
-- Left out on purpose: phone, email, address, notes, attachments, costs, bills, bank.
BEGIN;

CREATE TABLE IF NOT EXISTS public.sales_copy (
    company_id  uuid PRIMARY KEY REFERENCES public.companies(id) ON DELETE CASCADE,
    realm_id    text NOT NULL CHECK (length(realm_id) BETWEEN 1 AND 100),
    covers_from date,          -- NULL until the first download is complete
    read_at     timestamptz,   -- QuickBooks changes are included up to this moment
    checked_at  timestamptz,   -- last time the totals were compared with QuickBooks
    created_at  timestamptz NOT NULL DEFAULT now(),
    CHECK (covers_from IS NULL OR read_at IS NOT NULL),
    UNIQUE (company_id, realm_id)
);

-- Amounts are positive, as QuickBooks reports them, in the document's own currency.
-- abs(x) < 1e15 also refuses NaN and Infinity.
CREATE TABLE IF NOT EXISTS public.sales_copy_documents (
    company_id    uuid    NOT NULL,
    realm_id      text    NOT NULL,
    kind          text    NOT NULL CHECK (kind IN ('invoice','receipt','credit','refund')),
    qb_id         text    NOT NULL CHECK (length(qb_id) BETWEEN 1 AND 100),
    number        text,
    txn_date      date    NOT NULL,
    due_date      date,
    customer_id   text    NOT NULL,
    customer_name text    NOT NULL,
    status        text    NOT NULL,
    total         numeric NOT NULL CHECK (abs(total) < 1e15),
    balance       numeric CHECK (abs(balance) < 1e15),
    tax           numeric CHECK (abs(tax) < 1e15),
    currency      text,
    exchange_rate numeric CHECK (exchange_rate > 0 AND exchange_rate < 1e15),
    sales_rep     text,
    bill_back     boolean NOT NULL DEFAULT false,   -- charged to a supplier: not a sale
    -- item_id, name, quantity and amount only; money and quantities as text, so they stay exact.
    lines         jsonb   NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(lines) = 'array'),
    PRIMARY KEY (company_id, kind, qb_id),
    FOREIGN KEY (company_id, realm_id) REFERENCES public.sales_copy (company_id, realm_id) ON DELETE CASCADE,
    CHECK (kind <> 'invoice' OR balance IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS idx_sales_copy_documents_date
    ON public.sales_copy_documents (company_id, txn_date);
CREATE INDEX IF NOT EXISTS idx_sales_copy_documents_customer
    ON public.sales_copy_documents (company_id, customer_id, txn_date);
CREATE INDEX IF NOT EXISTS idx_sales_copy_documents_unpaid
    ON public.sales_copy_documents (company_id, due_date) WHERE kind = 'invoice' AND balance > 0;

CREATE TABLE IF NOT EXISTS public.sales_copy_payments (
    company_id  uuid    NOT NULL,
    realm_id    text    NOT NULL,
    qb_id       text    NOT NULL CHECK (length(qb_id) BETWEEN 1 AND 100),
    customer_id text    NOT NULL,
    paid_date   date    NOT NULL,
    amount      numeric NOT NULL CHECK (abs(amount) < 1e15),
    invoice_ids text[]  NOT NULL DEFAULT '{}',
    PRIMARY KEY (company_id, qb_id),
    FOREIGN KEY (company_id, realm_id) REFERENCES public.sales_copy (company_id, realm_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_sales_copy_payments_date
    ON public.sales_copy_payments (company_id, paid_date);

-- A copy can only be started for the QuickBooks company connected right now.
-- FOR SHARE makes it wait for a disconnect that is under way, and then refuse.
CREATE OR REPLACE FUNCTION public.sales_copy_needs_connection() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    PERFORM 1 FROM public.companies
     WHERE id = NEW.company_id AND qbo_realm_id = NEW.realm_id AND qb_type = 'online'
       FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'This QuickBooks company is not connected' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $fn$;
REVOKE ALL ON FUNCTION public.sales_copy_needs_connection() FROM PUBLIC, anon, authenticated, service_role;
DROP TRIGGER IF EXISTS trg_sales_copy_needs_connection ON public.sales_copy;
CREATE TRIGGER trg_sales_copy_needs_connection BEFORE INSERT OR UPDATE OF company_id, realm_id ON public.sales_copy
    FOR EACH ROW EXECUTE FUNCTION public.sales_copy_needs_connection();

-- Disconnecting QuickBooks, or connecting a different one, erases the copy in
-- the same transaction. An expired sign-in keeps the realm, so it keeps the copy.
CREATE OR REPLACE FUNCTION public.erase_sales_copy() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    DELETE FROM public.sales_copy WHERE company_id = NEW.id;
    RETURN NULL;
END $fn$;
REVOKE ALL ON FUNCTION public.erase_sales_copy() FROM PUBLIC, anon, authenticated, service_role;
DROP TRIGGER IF EXISTS trg_companies_erase_sales_copy ON public.companies;
CREATE TRIGGER trg_companies_erase_sales_copy AFTER UPDATE ON public.companies
    FOR EACH ROW WHEN (OLD.qbo_realm_id IS DISTINCT FROM NEW.qbo_realm_id OR OLD.qb_type IS DISTINCT FROM NEW.qb_type)
    EXECUTE FUNCTION public.erase_sales_copy();

DO $rls$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['sales_copy','sales_copy_documents','sales_copy_payments'] LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('DROP POLICY IF EXISTS company_isolation ON public.%I', t);
        EXECUTE format('CREATE POLICY company_isolation ON public.%I FOR ALL TO authenticated '
            'USING (company_id = (auth.jwt() ->> ''company_id'')::uuid) '
            'WITH CHECK (company_id = (auth.jwt() ->> ''company_id'')::uuid)', t);
        EXECUTE format('REVOKE ALL ON public.%I FROM PUBLIC, anon, authenticated, service_role', t);
        EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON public.%I TO service_role', t);
    END LOOP;
END $rls$;
COMMIT;
