-- Order entry: every order (email, rep, phone) is gathered into order_queue,
-- matched to the real customer and products, and reviewed by a person.
-- Everything starts switched off. Additive only: no existing column changes.
BEGIN;

CREATE TABLE IF NOT EXISTS public.order_entry_settings (
    company_id        uuid        PRIMARY KEY REFERENCES public.companies(id) ON DELETE CASCADE,
    -- Gather orders by itself at these local times ("HH:MM").
    collect_on        boolean     NOT NULL DEFAULT false,
    collect_times     jsonb       NOT NULL DEFAULT '["13:00","16:00"]'::jsonb
                      CHECK (jsonb_typeof(collect_times) = 'array' AND jsonb_array_length(collect_times) BETWEEN 1 AND 6),
    -- One-click entry into QuickBooks, separately for the two places.
    send_desk_orders  boolean     NOT NULL DEFAULT false,
    send_rep_orders   boolean     NOT NULL DEFAULT false,
    -- Email a rep to confirm what was understood.
    check_back_emails boolean     NOT NULL DEFAULT false,
    last_slot         text        NOT NULL DEFAULT '' CHECK (length(last_slot) <= 20),
    last_collected_at timestamptz,
    last_result       jsonb,
    last_error        text        NOT NULL DEFAULT '' CHECK (length(last_error) <= 300),
    updated_by        uuid        REFERENCES public.users(id) ON DELETE SET NULL,
    updated_at        timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE public.order_queue
    ADD COLUMN IF NOT EXISTS asked               jsonb,
    ADD COLUMN IF NOT EXISTS match_result        jsonb,
    ADD COLUMN IF NOT EXISTS match_choices       jsonb NOT NULL DEFAULT '{}'::jsonb,
    ADD COLUMN IF NOT EXISTS po_number           text  NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS collected_at        timestamptz,
    ADD COLUMN IF NOT EXISTS check_back          text  NOT NULL DEFAULT 'none',
    ADD COLUMN IF NOT EXISTS check_back_note     text  NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS check_back_thread   text  NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS check_back_at       timestamptz,
    ADD COLUMN IF NOT EXISTS entry_state         text  NOT NULL DEFAULT 'none',
    ADD COLUMN IF NOT EXISTS entry_note          text  NOT NULL DEFAULT '',
    ADD COLUMN IF NOT EXISTS entry_started_at    timestamptz,
    ADD COLUMN IF NOT EXISTS entered_at          timestamptz,
    ADD COLUMN IF NOT EXISTS entered_by          uuid REFERENCES public.users(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS qb_estimate_id      text,
    ADD COLUMN IF NOT EXISTS qb_estimate_number  text;

DO $checks$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'ck_order_queue_check_back'
                   AND conrelid = 'public.order_queue'::regclass) THEN
        ALTER TABLE public.order_queue ADD CONSTRAINT ck_order_queue_check_back
            CHECK (check_back IN ('none','asked','confirmed','changed'));
        ALTER TABLE public.order_queue ADD CONSTRAINT ck_order_queue_entry_state
            CHECK (entry_state IN ('none','sending','entered','failed','by_hand'));
        ALTER TABLE public.order_queue ADD CONSTRAINT ck_order_queue_entry_text
            CHECK (length(po_number) <= 40 AND length(check_back_note) <= 1000
                   AND length(check_back_thread) <= 300 AND length(entry_note) <= 300);
        -- An order says "entered" only with its QuickBooks number and a time.
        ALTER TABLE public.order_queue ADD CONSTRAINT ck_order_queue_entered
            CHECK (entry_state <> 'entered' OR (qb_estimate_id IS NOT NULL AND entered_at IS NOT NULL));
    END IF;
END
$checks$;

-- One QuickBooks estimate can belong to one order only.
CREATE UNIQUE INDEX IF NOT EXISTS uq_order_queue_estimate
    ON public.order_queue (company_id, qb_estimate_id) WHERE qb_estimate_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_order_queue_entry ON public.order_queue (company_id, entry_state, created_at DESC);

ALTER TABLE public.order_entry_settings ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS company_isolation ON public.order_entry_settings;
CREATE POLICY company_isolation ON public.order_entry_settings FOR ALL TO authenticated
    USING (company_id = (auth.jwt() ->> 'company_id')::uuid)
    WITH CHECK (company_id = (auth.jwt() ->> 'company_id')::uuid);
REVOKE ALL ON public.order_entry_settings FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT, INSERT, UPDATE ON public.order_entry_settings TO service_role;
COMMIT;
