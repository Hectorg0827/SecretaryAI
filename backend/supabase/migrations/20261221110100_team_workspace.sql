-- Lion BI team workspace: team tasks, onboarding checklists, company
-- knowledge base (process docs and company rules) and office templates.
--
-- Tenant isolation: every table carries company_id, has RLS enabled and a
-- company_id policy. Browser roles (anon, authenticated) get no table
-- privileges; the FastAPI backend (service_role) filters every query by the
-- authenticated company_id. Cross-table references are composite
-- (company_id, id) so a row can never point at another tenant's row, and
-- people references are checked against the same company by trigger.
-- No TRUNCATE for anyone but the owner; no DELETE on audit-style events.

-- ── helper: a referenced user must belong to the same company ─────────────
CREATE OR REPLACE FUNCTION public.team_workspace_same_company_user(
    p_company_id uuid, p_user_id uuid
) RETURNS boolean
LANGUAGE sql STABLE
SET search_path = pg_catalog, public, pg_temp
AS $$
    SELECT p_user_id IS NULL OR EXISTS (
        SELECT 1 FROM public.users u WHERE u.id = p_user_id AND u.company_id = p_company_id
    )
$$;
REVOKE ALL ON FUNCTION public.team_workspace_same_company_user(uuid, uuid) FROM PUBLIC, anon, authenticated;
GRANT EXECUTE ON FUNCTION public.team_workspace_same_company_user(uuid, uuid) TO service_role;

-- ── team tasks ─────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.team_tasks (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    title text NOT NULL CHECK (length(btrim(title)) BETWEEN 1 AND 200),
    details text NOT NULL DEFAULT '' CHECK (length(details) <= 4000),
    assigned_to uuid NOT NULL REFERENCES public.users(id),
    created_by uuid REFERENCES public.users(id),
    source text NOT NULL DEFAULT 'person' CHECK (source IN ('person', 'lola_alert')),
    source_ref text CHECK (source_ref IS NULL OR length(source_ref) <= 200),
    status text NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'in_progress', 'done', 'cancelled')),
    priority text NOT NULL DEFAULT 'normal' CHECK (priority IN ('low', 'normal', 'high')),
    due_at timestamptz,
    remind_at timestamptz,
    last_reminded_at timestamptz,
    follow_up_of uuid,
    completed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (company_id, id),
    FOREIGN KEY (company_id, follow_up_of) REFERENCES public.team_tasks(company_id, id),
    CHECK (source = 'person' OR source_ref IS NOT NULL),
    CHECK ((status = 'done') = (completed_at IS NOT NULL)),
    CHECK (follow_up_of IS NULL OR follow_up_of <> id)
);
-- A Lola alert creates at most one live task per alert reference.
CREATE UNIQUE INDEX IF NOT EXISTS uq_team_tasks_alert_ref
    ON public.team_tasks (company_id, source_ref)
    WHERE source = 'lola_alert' AND status IN ('open', 'in_progress');
CREATE INDEX IF NOT EXISTS idx_team_tasks_assignee
    ON public.team_tasks (company_id, assigned_to, status, due_at);
CREATE INDEX IF NOT EXISTS idx_team_tasks_reminders
    ON public.team_tasks (remind_at) WHERE status IN ('open', 'in_progress');

CREATE TABLE IF NOT EXISTS public.team_task_events (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL,
    task_id uuid NOT NULL,
    event_type text NOT NULL
        CHECK (event_type IN ('created', 'status_changed', 'reassigned', 'reminder', 'follow_up', 'note')),
    actor_id uuid REFERENCES public.users(id),
    note text NOT NULL DEFAULT '' CHECK (length(note) <= 2000),
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (company_id, task_id) REFERENCES public.team_tasks(company_id, id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_team_task_events_task
    ON public.team_task_events (company_id, task_id, created_at);

-- ── onboarding checklists ──────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.onboarding_templates (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    role text NOT NULL CHECK (role IN (
        'manager', 'sales_rep', 'back_office', 'viewer', 'warehouse', 'compliance', 'accounting',
        'finance_controller', 'ar_specialist', 'ap_specialist', 'pricing_billbacks')),
    title text NOT NULL CHECK (length(btrim(title)) BETWEEN 1 AND 200),
    -- [{"key": "...", "title": "...", "kind": "...", "due_offset_days": n}]
    items jsonb NOT NULL CHECK (jsonb_typeof(items) = 'array' AND jsonb_array_length(items) BETWEEN 1 AND 100),
    is_active boolean NOT NULL DEFAULT true,
    created_by uuid REFERENCES public.users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (company_id, id)
);
CREATE UNIQUE INDEX IF NOT EXISTS uq_onboarding_template_active_role
    ON public.onboarding_templates (company_id, role) WHERE is_active;

CREATE TABLE IF NOT EXISTS public.onboarding_assignments (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    user_id uuid NOT NULL REFERENCES public.users(id),
    template_id uuid NOT NULL,
    -- Frozen copy of the template items at assignment time; later template
    -- edits never rewrite a new hire's checklist.
    items jsonb NOT NULL CHECK (jsonb_typeof(items) = 'array'),
    start_date date NOT NULL,
    assigned_by uuid REFERENCES public.users(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (company_id, id),
    UNIQUE (company_id, user_id, template_id),
    FOREIGN KEY (company_id, template_id) REFERENCES public.onboarding_templates(company_id, id)
);

CREATE TABLE IF NOT EXISTS public.onboarding_item_completions (
    company_id uuid NOT NULL,
    assignment_id uuid NOT NULL,
    item_key text NOT NULL CHECK (length(item_key) BETWEEN 1 AND 80),
    completed_by uuid NOT NULL REFERENCES public.users(id),
    completed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (company_id, assignment_id, item_key),
    FOREIGN KEY (company_id, assignment_id)
        REFERENCES public.onboarding_assignments(company_id, id) ON DELETE CASCADE
);

-- ── company knowledge base (process docs + company rules) ─────────────────
CREATE TABLE IF NOT EXISTS public.knowledge_docs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    title text NOT NULL CHECK (length(btrim(title)) BETWEEN 1 AND 200),
    body text NOT NULL CHECK (length(btrim(body)) BETWEEN 1 AND 50000),
    category text NOT NULL DEFAULT 'process'
        CHECK (category IN ('process', 'company_rule', 'policy', 'how_to')),
    -- Empty array = visible to every active staff member of the company.
    visible_roles text[] NOT NULL DEFAULT '{}'::text[],
    created_by uuid REFERENCES public.users(id),
    updated_by uuid REFERENCES public.users(id),
    archived_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (company_id, id),
    CHECK (cardinality(visible_roles) <= 12)
);
CREATE INDEX IF NOT EXISTS idx_knowledge_docs_company
    ON public.knowledge_docs (company_id, category) WHERE archived_at IS NULL;

-- ── office document templates / forms ──────────────────────────────────────
CREATE TABLE IF NOT EXISTS public.office_templates (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id uuid NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    name text NOT NULL CHECK (length(btrim(name)) BETWEEN 1 AND 200),
    kind text NOT NULL DEFAULT 'form' CHECK (kind IN ('letter', 'form', 'checklist', 'email')),
    body text NOT NULL CHECK (length(btrim(body)) BETWEEN 1 AND 20000),
    visible_roles text[] NOT NULL DEFAULT '{}'::text[],
    created_by uuid REFERENCES public.users(id),
    archived_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (company_id, id)
);

-- ── same-company people checks ─────────────────────────────────────────────
CREATE OR REPLACE FUNCTION public.team_workspace_people_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, public, pg_temp
AS $$
DECLARE
    row_data jsonb := to_jsonb(NEW);
    column_name text;
BEGIN
    -- Only the person columns this table actually has are checked.
    FOREACH column_name IN ARRAY ARRAY[
        'assigned_to', 'created_by', 'updated_by', 'user_id', 'assigned_by', 'actor_id', 'completed_by'
    ] LOOP
        IF row_data ? column_name AND NOT public.team_workspace_same_company_user(
            NEW.company_id, NULLIF(row_data ->> column_name, '')::uuid
        ) THEN
            RAISE EXCEPTION 'Referenced person is not a member of this company';
        END IF;
    END LOOP;
    RETURN NEW;
END
$$;
REVOKE ALL ON FUNCTION public.team_workspace_people_guard() FROM PUBLIC, anon, authenticated;

DROP TRIGGER IF EXISTS team_tasks_people_guard ON public.team_tasks;
CREATE TRIGGER team_tasks_people_guard BEFORE INSERT OR UPDATE ON public.team_tasks
    FOR EACH ROW EXECUTE FUNCTION public.team_workspace_people_guard();
DROP TRIGGER IF EXISTS onboarding_templates_people_guard ON public.onboarding_templates;
CREATE TRIGGER onboarding_templates_people_guard BEFORE INSERT OR UPDATE ON public.onboarding_templates
    FOR EACH ROW EXECUTE FUNCTION public.team_workspace_people_guard();
DROP TRIGGER IF EXISTS onboarding_assignments_people_guard ON public.onboarding_assignments;
CREATE TRIGGER onboarding_assignments_people_guard BEFORE INSERT OR UPDATE ON public.onboarding_assignments
    FOR EACH ROW EXECUTE FUNCTION public.team_workspace_people_guard();
DROP TRIGGER IF EXISTS knowledge_docs_people_guard ON public.knowledge_docs;
CREATE TRIGGER knowledge_docs_people_guard BEFORE INSERT OR UPDATE ON public.knowledge_docs
    FOR EACH ROW EXECUTE FUNCTION public.team_workspace_people_guard();
DROP TRIGGER IF EXISTS office_templates_people_guard ON public.office_templates;
CREATE TRIGGER office_templates_people_guard BEFORE INSERT OR UPDATE ON public.office_templates
    FOR EACH ROW EXECUTE FUNCTION public.team_workspace_people_guard();
DROP TRIGGER IF EXISTS team_task_events_people_guard ON public.team_task_events;
CREATE TRIGGER team_task_events_people_guard BEFORE INSERT ON public.team_task_events
    FOR EACH ROW EXECUTE FUNCTION public.team_workspace_people_guard();
DROP TRIGGER IF EXISTS onboarding_completions_people_guard ON public.onboarding_item_completions;
CREATE TRIGGER onboarding_completions_people_guard BEFORE INSERT ON public.onboarding_item_completions
    FOR EACH ROW EXECUTE FUNCTION public.team_workspace_people_guard();

-- ── RLS, policies and privileges ───────────────────────────────────────────
DO $rls$
DECLARE
    t text;
BEGIN
    FOREACH t IN ARRAY ARRAY[
        'team_tasks', 'team_task_events', 'onboarding_templates', 'onboarding_assignments',
        'onboarding_item_completions', 'knowledge_docs', 'office_templates'
    ] LOOP
        EXECUTE format('ALTER TABLE public.%I ENABLE ROW LEVEL SECURITY', t);
        EXECUTE format('REVOKE ALL ON TABLE public.%I FROM PUBLIC, anon, authenticated', t);
        EXECUTE format('DROP POLICY IF EXISTS company_isolation ON public.%I', t);
        -- Defense in depth only: authenticated has no grants today. If a
        -- future migration grants reads, this still pins them to the tenant.
        EXECUTE format(
            'CREATE POLICY company_isolation ON public.%I FOR SELECT TO authenticated '
            'USING (company_id = (auth.jwt() ->> ''company_id'')::uuid)', t);
    END LOOP;
END
$rls$;

GRANT SELECT, INSERT, UPDATE ON TABLE
    public.team_tasks, public.onboarding_templates, public.onboarding_assignments,
    public.knowledge_docs, public.office_templates
    TO service_role;
-- Task history and checklist completions are append-only for the backend.
GRANT SELECT, INSERT ON TABLE public.team_task_events, public.onboarding_item_completions
    TO service_role;
