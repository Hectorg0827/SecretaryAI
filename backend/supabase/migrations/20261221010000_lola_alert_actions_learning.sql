-- Lola alert actions, learning and trust (workstream: one-tap alert actions).
-- Required by: backend/app/api/alert_actions.py,
--              backend/app/intelligence/alert_relevance.py,
--              backend/app/scheduler/alert_routing.py
--
-- Three tenant-scoped tables:
--   lola_alert_taps        - every one-tap action a person took on an alert
--                            (feed event, inbox item, briefing entry or compliance finding).
--   lola_alert_preferences - one row per user: quiet hours and time zone.
--   lola_deferred_alerts   - routine alerts held during a user's quiet hours,
--                            released with the next morning briefing.
--
-- Security: RLS on, default grants revoked, read-only company-scoped SELECT for
-- authenticated clients, writes only through the trusted API (service_role),
-- which also checks the JWT company_id. TRUNCATE is never granted to
-- PUBLIC/anon/authenticated (it bypasses RLS).

CREATE TABLE IF NOT EXISTS public.lola_alert_taps (
    id            uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id    uuid        NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    user_id       uuid        NOT NULL,
    item_source   text        NOT NULL,
    item_id       text        NOT NULL,
    alert_type    text        NOT NULL,
    entity_id     text        NOT NULL DEFAULT '',
    action        text        NOT NULL,
    snooze_until  timestamptz,
    draft_id      uuid,
    created_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_lola_alert_taps_source CHECK (item_source IN ('feed', 'inbox', 'briefing', 'compliance')),
    CONSTRAINT ck_lola_alert_taps_action CHECK (action IN (
        'do_it', 'edit', 'snooze', 'tell_me_more', 'not_relevant'
    )),
    CONSTRAINT ck_lola_alert_taps_snooze CHECK (
        (action = 'snooze') = (snooze_until IS NOT NULL)
    ),
    CONSTRAINT ck_lola_alert_taps_lengths CHECK (
        char_length(item_id) <= 200 AND char_length(alert_type) <= 100
        AND char_length(entity_id) <= 200
    )
);

CREATE INDEX IF NOT EXISTS idx_lola_alert_taps_company_type
    ON public.lola_alert_taps (company_id, alert_type, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_lola_alert_taps_user_item
    ON public.lola_alert_taps (company_id, user_id, item_source, item_id, created_at DESC);

CREATE TABLE IF NOT EXISTS public.lola_alert_preferences (
    user_id              uuid        PRIMARY KEY,
    company_id           uuid        NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    timezone             text        NOT NULL DEFAULT 'UTC',
    quiet_hours_enabled  boolean     NOT NULL DEFAULT false,
    quiet_start          time        NOT NULL DEFAULT '20:00',
    quiet_end            time        NOT NULL DEFAULT '07:00',
    quiet_weekends       boolean     NOT NULL DEFAULT false,
    updated_at           timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_lola_alert_preferences_tz CHECK (char_length(timezone) BETWEEN 1 AND 64)
);

CREATE INDEX IF NOT EXISTS idx_lola_alert_preferences_company
    ON public.lola_alert_preferences (company_id);

CREATE TABLE IF NOT EXISTS public.lola_deferred_alerts (
    id           uuid        PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id   uuid        NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    user_id      uuid        NOT NULL,
    alert_type   text        NOT NULL,
    title        text        NOT NULL,
    body         text        NOT NULL,
    data         jsonb       NOT NULL DEFAULT '{}'::jsonb,
    urgency      text        NOT NULL DEFAULT 'routine',
    release_at   timestamptz NOT NULL,
    released_at  timestamptz,
    created_at   timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT ck_lola_deferred_alerts_urgency CHECK (urgency IN ('routine', 'urgent'))
);

CREATE INDEX IF NOT EXISTS idx_lola_deferred_alerts_due
    ON public.lola_deferred_alerts (company_id, released_at, release_at);

ALTER TABLE public.lola_alert_taps        ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.lola_alert_preferences ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.lola_deferred_alerts   ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON TABLE public.lola_alert_taps        FROM PUBLIC, anon, authenticated;
REVOKE ALL ON TABLE public.lola_alert_preferences FROM PUBLIC, anon, authenticated;
REVOKE ALL ON TABLE public.lola_deferred_alerts   FROM PUBLIC, anon, authenticated;

DROP POLICY IF EXISTS "lola_alert_taps_company_isolation" ON public.lola_alert_taps;
CREATE POLICY "lola_alert_taps_company_isolation" ON public.lola_alert_taps
    FOR SELECT TO authenticated
    USING (company_id = (auth.jwt() ->> 'company_id')::uuid);

DROP POLICY IF EXISTS "lola_alert_preferences_company_isolation" ON public.lola_alert_preferences;
CREATE POLICY "lola_alert_preferences_company_isolation" ON public.lola_alert_preferences
    FOR SELECT TO authenticated
    USING (company_id = (auth.jwt() ->> 'company_id')::uuid);

DROP POLICY IF EXISTS "lola_deferred_alerts_company_isolation" ON public.lola_deferred_alerts;
CREATE POLICY "lola_deferred_alerts_company_isolation" ON public.lola_deferred_alerts
    FOR SELECT TO authenticated
    USING (company_id = (auth.jwt() ->> 'company_id')::uuid);

GRANT SELECT ON TABLE public.lola_alert_taps        TO authenticated;
GRANT SELECT ON TABLE public.lola_alert_preferences TO authenticated;
GRANT SELECT ON TABLE public.lola_deferred_alerts   TO authenticated;

GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.lola_alert_taps        TO service_role;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.lola_alert_preferences TO service_role;
GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.lola_deferred_alerts   TO service_role;
