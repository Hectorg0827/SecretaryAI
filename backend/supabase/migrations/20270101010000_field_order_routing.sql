-- Explicit, opt-in routing of field sales orders. Existing companies keep the review queue.
BEGIN;
ALTER TABLE public.order_entry_settings
    ADD COLUMN IF NOT EXISTS field_order_route text NOT NULL DEFAULT 'queue'
        CHECK (field_order_route IN ('queue','email','quickbooks')),
    ADD COLUMN IF NOT EXISTS field_order_email text NOT NULL DEFAULT ''
        CHECK (length(field_order_email) <= 320);
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='ck_field_order_email_destination'
                   AND conrelid='public.order_entry_settings'::regclass) THEN
        ALTER TABLE public.order_entry_settings ADD CONSTRAINT ck_field_order_email_destination
          CHECK (field_order_route <> 'email' OR
                 field_order_email ~ '^[^@,;<>[:space:]]+@[^@,;<>[:space:]]+\.[^@,;<>[:space:]]+$');
    END IF;
END $$;
COMMIT;
