-- Import pipeline, inventory and warehouse (Logistics v1.1, LOGISTICS_ENABLED
-- stays false by default). Three server-only tables:
--
--   inventory_lot_movements   append-only lot ledger: supplier -> receipt ->
--                             customer invoice. Drives the recall report.
--                             History: company FK is ON DELETE RESTRICT (#206).
--   sku_supply_profiles       per-SKU pack/container/MOQ/lead-time settings
--                             used by reorder and container-fill planning.
--   vessel_tracking_subscriptions
--                             which container/B/L is tracked with which
--                             provider (Terminal49, Vizion) and the provider's
--                             reference id. ETA changes themselves are written
--                             to the append-only logistics_events ledger.
--
-- All access goes through the backend (explicit company_id filters + role
-- checks). RLS is enabled with tenant SELECT policies as defense in depth, but
-- no privileges are granted to anon/authenticated, so clients are denied.
-- Quantities are exact NUMERIC, never floating point.
-- Not applied to any hosted Supabase project.

-- ─── Lot ledger ──────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.inventory_lot_movements (
    movement_id      uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id       uuid        NOT NULL REFERENCES public.companies(id) ON DELETE RESTRICT,
    movement_type    text        NOT NULL,
    sku              text        NOT NULL CHECK (length(btrim(sku)) BETWEEN 1 AND 120),
    lot_code         text        NOT NULL CHECK (length(btrim(lot_code)) BETWEEN 1 AND 120),
    quantity_cases   numeric(18,4) NOT NULL CHECK (quantity_cases > 0),
    occurred_on      date        NOT NULL,
    expiry_date      date,
    supplier_id      text        NOT NULL DEFAULT '',
    supplier_name    text        NOT NULL DEFAULT '',
    shipment_id      text        NOT NULL DEFAULT '',
    po_number        text        NOT NULL DEFAULT '',
    receipt_ref      text        NOT NULL DEFAULT '',
    customer_id      text        NOT NULL DEFAULT '',
    customer_name    text        NOT NULL DEFAULT '',
    invoice_ref      text        NOT NULL DEFAULT '',
    invoice_line_ref text        NOT NULL DEFAULT '',
    source_system    text        NOT NULL,
    recorded_by      text        NOT NULL DEFAULT '',
    idempotency_key  text        NOT NULL,
    recorded_at      timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_inventory_lot_movements_idem UNIQUE (company_id, idempotency_key),
    CONSTRAINT ck_inventory_lot_movement_type CHECK (
        movement_type IN ('receipt', 'sale_allocation', 'customer_return', 'adjustment_out')
    ),
    -- A receipt names its supplier and receipt; a sale names customer + invoice.
    CONSTRAINT ck_inventory_lot_receipt_refs CHECK (
        movement_type <> 'receipt' OR (receipt_ref <> '' AND (supplier_id <> '' OR supplier_name <> ''))
    ),
    CONSTRAINT ck_inventory_lot_sale_refs CHECK (
        movement_type NOT IN ('sale_allocation', 'customer_return')
        OR (customer_id <> '' AND invoice_ref <> '')
    )
);

CREATE INDEX IF NOT EXISTS idx_inventory_lot_movements_lot
    ON public.inventory_lot_movements (company_id, sku, lot_code);
CREATE INDEX IF NOT EXISTS idx_inventory_lot_movements_customer
    ON public.inventory_lot_movements (company_id, customer_id);

ALTER TABLE public.inventory_lot_movements ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.inventory_lot_movements FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT, INSERT ON TABLE public.inventory_lot_movements TO service_role;
DROP POLICY IF EXISTS tenant_inventory_lot_movements ON public.inventory_lot_movements;
CREATE POLICY tenant_inventory_lot_movements ON public.inventory_lot_movements
    FOR SELECT USING (company_id = (auth.jwt() ->> 'company_id')::uuid);

CREATE OR REPLACE FUNCTION public.reject_inventory_lot_movement_rewrite()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $lot_append_only$
BEGIN
    RAISE EXCEPTION 'inventory_lot_movements is append-only (% not allowed)', TG_OP;
END;
$lot_append_only$;

DROP TRIGGER IF EXISTS trg_inventory_lot_movements_append_only ON public.inventory_lot_movements;
CREATE TRIGGER trg_inventory_lot_movements_append_only
    BEFORE UPDATE OR DELETE ON public.inventory_lot_movements
    FOR EACH ROW EXECUTE FUNCTION public.reject_inventory_lot_movement_rewrite();

-- Outbound movements (sales, write-offs) may never oversell a lot, even when
-- two workers allocate at once. Each insert takes a transaction-scoped
-- advisory lock for its company + SKU + lot, then re-reads the committed
-- balance (READ COMMITTED: a new snapshot after the lock is acquired) plus
-- rows already inserted earlier in the same statement.
CREATE OR REPLACE FUNCTION public.guard_inventory_lot_balance()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, pg_temp
AS $lot_balance$
DECLARE
    available numeric;
BEGIN
    IF NEW.movement_type NOT IN ('sale_allocation', 'adjustment_out') THEN
        RETURN NEW;
    END IF;
    PERFORM pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(
        'inventory_lot:' || NEW.company_id::text || ':' || upper(btrim(NEW.sku)) || ':'
        || upper(btrim(NEW.lot_code)), 0));
    -- A retried, already-committed movement is skipped by ON CONFLICT DO
    -- NOTHING; it must not be counted against its own balance.
    IF EXISTS (SELECT 1 FROM public.inventory_lot_movements d
                WHERE d.company_id = NEW.company_id AND d.idempotency_key = NEW.idempotency_key) THEN
        RETURN NEW;
    END IF;
    SELECT COALESCE(sum(CASE WHEN m.movement_type IN ('receipt', 'customer_return')
                             THEN m.quantity_cases ELSE -m.quantity_cases END), 0)
      INTO available
      FROM public.inventory_lot_movements m
     WHERE m.company_id = NEW.company_id
       AND upper(btrim(m.sku)) = upper(btrim(NEW.sku))
       AND upper(btrim(m.lot_code)) = upper(btrim(NEW.lot_code));
    IF NEW.quantity_cases > available THEN
        RAISE EXCEPTION 'insufficient lot balance for % lot % (available %, requested %)',
            NEW.sku, NEW.lot_code, available, NEW.quantity_cases
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END;
$lot_balance$;

DROP TRIGGER IF EXISTS trg_inventory_lot_movements_balance ON public.inventory_lot_movements;
CREATE TRIGGER trg_inventory_lot_movements_balance
    BEFORE INSERT ON public.inventory_lot_movements
    FOR EACH ROW EXECUTE FUNCTION public.guard_inventory_lot_balance();

-- ─── Per-SKU supply profile ──────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.sku_supply_profiles (
    company_id            uuid        NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    sku                   text        NOT NULL CHECK (length(btrim(sku)) BETWEEN 1 AND 120),
    cases_per_pallet      integer     CHECK (cases_per_pallet IS NULL OR cases_per_pallet > 0),
    pallets_per_20ft      integer     CHECK (pallets_per_20ft IS NULL OR pallets_per_20ft > 0),
    pallets_per_40ft      integer     CHECK (pallets_per_40ft IS NULL OR pallets_per_40ft > 0),
    moq_cases             numeric(18,4) CHECK (moq_cases IS NULL OR moq_cases >= 0),
    lead_time_days        integer     CHECK (lead_time_days IS NULL OR lead_time_days BETWEEN 1 AND 730),
    service_level         numeric(4,3) CHECK (service_level IS NULL OR service_level IN (0.880, 0.930, 0.950, 0.970, 0.990)),
    safety_stock_override numeric(18,4) CHECK (safety_stock_override IS NULL OR safety_stock_override >= 0),
    updated_by            text        NOT NULL DEFAULT '',
    updated_at            timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (company_id, sku)
);
ALTER TABLE public.sku_supply_profiles ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.sku_supply_profiles FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT, INSERT, UPDATE ON TABLE public.sku_supply_profiles TO service_role;
DROP POLICY IF EXISTS tenant_sku_supply_profiles ON public.sku_supply_profiles;
CREATE POLICY tenant_sku_supply_profiles ON public.sku_supply_profiles
    FOR SELECT USING (company_id = (auth.jwt() ->> 'company_id')::uuid);

-- ─── Ocean container tracking subscriptions ─────────────────────────────────
CREATE TABLE IF NOT EXISTS public.vessel_tracking_subscriptions (
    subscription_id   uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id        uuid        NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    shipment_id       text        NOT NULL,
    provider          text        NOT NULL CHECK (provider IN ('terminal49', 'vizion')),
    container_number  text        NOT NULL DEFAULT '',
    bol_number        text        NOT NULL DEFAULT '',
    carrier_scac      text        NOT NULL DEFAULT '',
    provider_ref      text        NOT NULL DEFAULT '',
    status            text        NOT NULL DEFAULT 'pending'
                      CHECK (status IN ('pending', 'active', 'failed', 'stopped')),
    last_eta          date,
    last_polled_at    timestamptz,
    last_error        text        NOT NULL DEFAULT '',
    created_at        timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_vessel_tracking_identifier CHECK (container_number <> '' OR bol_number <> ''),
    CONSTRAINT uq_vessel_tracking UNIQUE (company_id, provider, shipment_id, container_number, bol_number)
);
ALTER TABLE public.vessel_tracking_subscriptions ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON TABLE public.vessel_tracking_subscriptions FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT, INSERT, UPDATE ON TABLE public.vessel_tracking_subscriptions TO service_role;
DROP POLICY IF EXISTS tenant_vessel_tracking_subscriptions ON public.vessel_tracking_subscriptions;
CREATE POLICY tenant_vessel_tracking_subscriptions ON public.vessel_tracking_subscriptions
    FOR SELECT USING (company_id = (auth.jwt() ->> 'company_id')::uuid);
