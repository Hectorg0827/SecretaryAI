-- Sales Desk: market / channel on each queued order (workstream: sales ops).
-- Required by: backend/app/api/sales_ops/orders.py (channel on create/confirm,
-- POST /orders/{id}/channel, GET /orders/by-channel).
--
-- Additive only: one nullable column, one CHECK constraint and one index on
-- public.order_queue. No drops, no data rewrites. Existing rows stay NULL,
-- which the app shows as "Unassigned". Safe to run more than once.
--
-- Tenant isolation is unchanged: order_queue already has RLS enabled, the
-- company_isolation policy keyed on the JWT company_id, and no browser-role
-- grants (see 20261221080000_sales_ops.sql). The allowed values must match
-- CHANNELS in backend/app/intelligence/sales_ops/order_queue.py.

ALTER TABLE public.order_queue ADD COLUMN IF NOT EXISTS channel text;

DO $channel$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'ck_order_queue_channel' AND conrelid = 'public.order_queue'::regclass
    ) THEN
        ALTER TABLE public.order_queue ADD CONSTRAINT ck_order_queue_channel CHECK (
            channel IS NULL OR channel IN (
                'on_premise','off_premise','retail_chain','ecommerce','export','other'));
    END IF;
END
$channel$;

CREATE INDEX IF NOT EXISTS idx_order_queue_channel ON public.order_queue (company_id, channel);

COMMENT ON COLUMN public.order_queue.channel IS
    'Market/channel the order was sold into; NULL = unassigned.';
