-- Lion BI Team Link: collaboration between each person's Lola.
--
-- Golden rule: by default a Lola never answers another Lola on her own. The
-- person who owns the data sees the request and the exact prepared answer and
-- taps Accept, Edit or Decline; only then is it delivered. Opt-in auto-answer
-- rules are explicit, per person / topic, overridden by "always ask" topics
-- and by company-wide owner limits, and every auto answer is logged.
--
-- All writes go through the FastAPI service-role path, which re-checks the
-- authenticated company and participant. Authenticated clients may only READ
-- their own rows (participant-scoped RLS); they hold no INSERT/UPDATE/DELETE.
-- No TRUNCATE for any client role. The event log is append-only.
--
-- Outside partners are NOT in scope: `audience` is constrained to 'internal'.
-- A future partner flow must add a new value with its own review.

CREATE TABLE IF NOT EXISTS team_link_requests (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK (kind IN ('ask', 'share')),
    audience TEXT NOT NULL DEFAULT 'internal' CHECK (audience IN ('internal')),
    requester_user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    responder_user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    topic TEXT NOT NULL CHECK (length(btrim(topic)) BETWEEN 1 AND 40),
    question TEXT NOT NULL CHECK (length(question) BETWEEN 1 AND 2000),
    record_ref JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(record_ref) = 'object'),
    urgency TEXT NOT NULL DEFAULT 'normal' CHECK (urgency IN ('normal', 'urgent')),
    trigger_kind TEXT CHECK (trigger_kind IS NULL OR length(trigger_kind) BETWEEN 1 AND 60),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN (
        'pending', 'waiting_busy', 'delivered', 'declined', 'expired', 'cancelled'
    )),
    draft_answer TEXT CHECK (draft_answer IS NULL OR length(draft_answer) <= 8000),
    draft_sources JSONB NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(draft_sources) = 'array'),
    draft_prepared_at TIMESTAMPTZ,
    final_answer TEXT CHECK (final_answer IS NULL OR length(final_answer) <= 8000),
    decision TEXT CHECK (decision IS NULL OR decision IN ('accepted', 'edited', 'declined', 'auto_answered')),
    decided_by UUID REFERENCES users(id),
    decided_at TIMESTAMPTZ,
    delivered_at TIMESTAMPTZ,
    requester_seen_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ NOT NULL,
    reminder_sent_at TIMESTAMPTZ,
    escalated_to UUID REFERENCES users(id),
    escalated_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (company_id, id),
    CHECK (requester_user_id <> responder_user_id),
    CHECK (status <> 'delivered' OR (final_answer IS NOT NULL AND delivered_at IS NOT NULL AND decision IS NOT NULL)),
    CHECK (status <> 'declined' OR final_answer IS NULL)
);
CREATE INDEX IF NOT EXISTS idx_team_link_requests_responder
    ON team_link_requests (company_id, responder_user_id, status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_team_link_requests_requester
    ON team_link_requests (company_id, requester_user_id, status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_team_link_requests_open_expiry
    ON team_link_requests (expires_at) WHERE status IN ('pending', 'waiting_busy');

-- Per-person controls.
CREATE TABLE IF NOT EXISTS team_link_preferences (
    company_id UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    busy_mode BOOLEAN NOT NULL DEFAULT FALSE,
    busy_until TIMESTAMPTZ,
    private_topics TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
    always_ask_topics TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
    auto_answer_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (company_id, user_id),
    CHECK (cardinality(private_topics) <= 50 AND cardinality(always_ask_topics) <= 50)
);

-- Opt-in auto-answer rules owned by the responder (the owner of the data).
CREATE TABLE IF NOT EXISTS team_link_auto_rules (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    owner_user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    requester_user_id UUID REFERENCES users(id) ON DELETE CASCADE,
    topic TEXT CHECK (topic IS NULL OR length(btrim(topic)) BETWEEN 1 AND 40),
    enabled BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (requester_user_id IS NOT NULL OR topic IS NOT NULL),
    CHECK (requester_user_id IS NULL OR requester_user_id <> owner_user_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_team_link_auto_rules_scope
    ON team_link_auto_rules (company_id, owner_user_id,
        coalesce(requester_user_id, '00000000-0000-0000-0000-000000000000'::uuid),
        coalesce(topic, ''));

-- Company-wide limits set by the owner (e.g. nobody can auto-share margins).
CREATE TABLE IF NOT EXISTS team_link_company_policy (
    company_id UUID PRIMARY KEY REFERENCES companies(id) ON DELETE CASCADE,
    never_auto_topics TEXT[] NOT NULL DEFAULT ARRAY['margins', 'pay', 'personal']::TEXT[],
    blocked_topics TEXT[] NOT NULL DEFAULT ARRAY['pay', 'personal']::TEXT[],
    expiry_hours INTEGER NOT NULL DEFAULT 48 CHECK (expiry_hours BETWEEN 1 AND 720),
    escalation_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    escalation_after_hours INTEGER NOT NULL DEFAULT 4 CHECK (escalation_after_hours BETWEEN 1 AND 168),
    escalation_user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    updated_by UUID REFERENCES users(id) ON DELETE SET NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Lola's smart-trigger suggestions ("Share the latest landed cost with Carlos?").
CREATE TABLE IF NOT EXISTS team_link_suggestions (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    holder_user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    recipient_user_id UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    trigger_kind TEXT NOT NULL CHECK (length(trigger_kind) BETWEEN 1 AND 60),
    topic TEXT NOT NULL CHECK (length(btrim(topic)) BETWEEN 1 AND 40),
    prompt TEXT NOT NULL CHECK (length(prompt) BETWEEN 1 AND 500),
    dedupe_key TEXT NOT NULL CHECK (length(dedupe_key) BETWEEN 1 AND 200),
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'shared', 'dismissed')),
    request_id UUID,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    decided_at TIMESTAMPTZ,
    UNIQUE (company_id, dedupe_key),
    CHECK (holder_user_id <> recipient_user_id),
    FOREIGN KEY (company_id, request_id) REFERENCES team_link_requests (company_id, id)
);
CREATE INDEX IF NOT EXISTS idx_team_link_suggestions_holder
    ON team_link_suggestions (company_id, holder_user_id, status, created_at DESC);

-- Append-only log: who asked, who approved, what was shared, when. The
-- owner view reads topic/status/time only, never question or answer text.
CREATE TABLE IF NOT EXISTS team_link_events (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    request_id UUID,
    event TEXT NOT NULL CHECK (event IN (
        'created', 'held_busy', 'prepared', 'accepted', 'edited', 'declined',
        'auto_answered', 'delivered', 'expired', 'reminded', 'escalated',
        'cancelled', 'suggestion_shared', 'suggestion_dismissed'
    )),
    actor_user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    requester_user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    responder_user_id UUID REFERENCES users(id) ON DELETE SET NULL,
    topic TEXT,
    shared_answer_sha256 TEXT CHECK (shared_answer_sha256 IS NULL OR shared_answer_sha256 ~ '^[0-9a-f]{64}$'),
    shared_answer_chars INTEGER CHECK (shared_answer_chars IS NULL OR shared_answer_chars >= 0),
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(metadata) = 'object'),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    FOREIGN KEY (company_id, request_id) REFERENCES team_link_requests (company_id, id)
);
CREATE INDEX IF NOT EXISTS idx_team_link_events_company
    ON team_link_events (company_id, created_at DESC);

CREATE OR REPLACE FUNCTION team_link_events_append_only()
RETURNS trigger LANGUAGE plpgsql
SET search_path = pg_catalog, public, pg_temp AS $tle$
BEGIN
    RAISE EXCEPTION 'team_link_events is append-only' USING ERRCODE = '42501';
END
$tle$;
DROP TRIGGER IF EXISTS trg_team_link_events_append_only ON team_link_events;
CREATE TRIGGER trg_team_link_events_append_only
    BEFORE UPDATE OR DELETE ON team_link_events
    FOR EACH ROW EXECUTE FUNCTION team_link_events_append_only();

ALTER TABLE team_link_requests ENABLE ROW LEVEL SECURITY;
ALTER TABLE team_link_preferences ENABLE ROW LEVEL SECURITY;
ALTER TABLE team_link_auto_rules ENABLE ROW LEVEL SECURITY;
ALTER TABLE team_link_company_policy ENABLE ROW LEVEL SECURITY;
ALTER TABLE team_link_suggestions ENABLE ROW LEVEL SECURITY;
ALTER TABLE team_link_events ENABLE ROW LEVEL SECURITY;

-- Participant-scoped reads: a teammate never sees another pair's exchange.
CREATE POLICY team_link_requests_participant_read ON team_link_requests FOR SELECT
    USING (company_id = (auth.jwt()->>'company_id')::UUID
           AND (auth.jwt()->>'sub')::UUID IN (requester_user_id, responder_user_id));
CREATE POLICY team_link_preferences_self_read ON team_link_preferences FOR SELECT
    USING (company_id = (auth.jwt()->>'company_id')::UUID
           AND user_id = (auth.jwt()->>'sub')::UUID);
CREATE POLICY team_link_auto_rules_owner_read ON team_link_auto_rules FOR SELECT
    USING (company_id = (auth.jwt()->>'company_id')::UUID
           AND owner_user_id = (auth.jwt()->>'sub')::UUID);
CREATE POLICY team_link_company_policy_tenant_read ON team_link_company_policy FOR SELECT
    USING (company_id = (auth.jwt()->>'company_id')::UUID);
CREATE POLICY team_link_suggestions_holder_read ON team_link_suggestions FOR SELECT
    USING (company_id = (auth.jwt()->>'company_id')::UUID
           AND holder_user_id = (auth.jwt()->>'sub')::UUID);
CREATE POLICY team_link_events_participant_read ON team_link_events FOR SELECT
    USING (company_id = (auth.jwt()->>'company_id')::UUID
           AND (auth.jwt()->>'sub')::UUID IN (requester_user_id, responder_user_id, actor_user_id));

REVOKE ALL ON team_link_requests, team_link_preferences, team_link_auto_rules,
    team_link_company_policy, team_link_suggestions, team_link_events
    FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT ON team_link_preferences, team_link_auto_rules,
    team_link_company_policy, team_link_suggestions, team_link_events
    TO authenticated;
-- Requests: column-level SELECT only. The prepared draft (draft_answer,
-- draft_sources, draft_prepared_at) is the responder's private working copy
-- and is never readable by a client role, so a requester cannot see an
-- answer before Accept/Edit, or after Decline. Only final_answer, which is
-- set on delivery, is shared.
GRANT SELECT (id, company_id, kind, audience, requester_user_id, responder_user_id,
    topic, question, record_ref, urgency, trigger_kind, status, final_answer,
    decision, decided_by, decided_at, delivered_at, requester_seen_at, expires_at,
    reminder_sent_at, escalated_to, escalated_at, created_at, updated_at)
    ON team_link_requests TO authenticated;
GRANT SELECT, INSERT, UPDATE ON team_link_requests, team_link_preferences,
    team_link_company_policy, team_link_suggestions
    TO service_role;
GRANT SELECT, INSERT, UPDATE, DELETE ON team_link_auto_rules TO service_role;
GRANT SELECT, INSERT ON team_link_events TO service_role;
REVOKE ALL ON FUNCTION team_link_events_append_only() FROM PUBLIC;
