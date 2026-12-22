-- Lion BI: owner goals, watch items and background research findings.
--
-- owner_goals        company goals (sales targets, launches) with deadline,
--                    linked brands/states and a blockers list.
-- watch_items        topics the owner asked Lola to keep an eye on
--                    ("New Jersey rules for RTDs"), with optional feeds.
-- research_findings  items found by the background research job. Every
--                    finding starts 'unverified' and is never used as fact
--                    until a person confirms it.
--
-- Access model: server-only (the FastAPI layer filters every query by the
-- authenticated user's company_id). Browser roles get no grants; RLS is on and
-- a company_id SELECT policy exists as defense in depth. No DELETE or TRUNCATE
-- for any runtime role: goals and watch items are archived, findings rejected.

CREATE TABLE IF NOT EXISTS public.owner_goals (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id    uuid NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    title         text NOT NULL CHECK (length(btrim(title)) BETWEEN 1 AND 200),
    description   text NOT NULL DEFAULT '' CHECK (length(description) <= 2000),
    goal_type     text NOT NULL DEFAULT 'other'
                  CHECK (goal_type IN ('sales_target','launch','other')),
    metric        text CHECK (metric IS NULL OR metric IN ('net_sales','cases')),
    target_value  numeric(18,2) CHECK (target_value IS NULL OR target_value > 0),
    currency      text NOT NULL DEFAULT 'USD' CHECK (currency ~ '^[A-Z]{3}$'),
    period_start  date,
    deadline      date,
    brands        text[] NOT NULL DEFAULT '{}' CHECK (cardinality(brands) <= 20),
    states        text[] NOT NULL DEFAULT '{}' CHECK (cardinality(states) <= 60),
    blockers      jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(blockers) = 'array'),
    status        text NOT NULL DEFAULT 'proposed'
                  CHECK (status IN ('proposed','active','achieved','missed','archived')),
    created_via   text NOT NULL DEFAULT 'web' CHECK (created_via IN ('web','chat')),
    created_by    uuid REFERENCES public.users(id) ON DELETE SET NULL,
    confirmed_by  uuid REFERENCES public.users(id) ON DELETE SET NULL,
    confirmed_at  timestamptz,
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    UNIQUE (company_id, id),
    CHECK (period_start IS NULL OR deadline IS NULL OR deadline >= period_start),
    CHECK ((metric IS NULL) = (target_value IS NULL)),
    CHECK (status IN ('proposed','archived') OR confirmed_at IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS idx_owner_goals_company_status
    ON public.owner_goals (company_id, status, deadline);

CREATE TABLE IF NOT EXISTS public.watch_items (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id      uuid NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    topic           text NOT NULL CHECK (length(btrim(topic)) BETWEEN 1 AND 200),
    region          text NOT NULL DEFAULT '' CHECK (length(region) <= 80),
    product_type    text NOT NULL DEFAULT '' CHECK (length(product_type) <= 80),
    frequency       text NOT NULL DEFAULT 'weekly'
                    CHECK (frequency IN ('daily','weekly','monthly')),
    feed_urls       text[] NOT NULL DEFAULT '{}' CHECK (cardinality(feed_urls) <= 10),
    keywords        text[] NOT NULL DEFAULT '{}' CHECK (cardinality(keywords) <= 20),
    status          text NOT NULL DEFAULT 'proposed'
                    CHECK (status IN ('proposed','active','paused','archived')),
    created_via     text NOT NULL DEFAULT 'web' CHECK (created_via IN ('web','chat')),
    created_by      uuid REFERENCES public.users(id) ON DELETE SET NULL,
    confirmed_by    uuid REFERENCES public.users(id) ON DELETE SET NULL,
    confirmed_at    timestamptz,
    last_checked_at timestamptz,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    UNIQUE (company_id, id),
    CHECK (status IN ('proposed','archived') OR confirmed_at IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS idx_watch_items_company_status
    ON public.watch_items (company_id, status);

CREATE TABLE IF NOT EXISTS public.research_findings (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id          uuid NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    watch_item_id       uuid NOT NULL,
    source_adapter      text NOT NULL CHECK (length(btrim(source_adapter)) BETWEEN 1 AND 40),
    source_url          text NOT NULL CHECK (source_url ~ '^https?://' AND length(source_url) <= 2000),
    feed_url            text NOT NULL DEFAULT '' CHECK (length(feed_url) <= 2000),
    title               text NOT NULL CHECK (length(btrim(title)) BETWEEN 1 AND 500),
    excerpt             text NOT NULL DEFAULT '' CHECK (length(excerpt) <= 4000),
    published_at        timestamptz,
    fingerprint         text NOT NULL CHECK (fingerprint ~ '^[0-9a-f]{64}$'),
    verification_status text NOT NULL DEFAULT 'unverified'
                        CHECK (verification_status IN ('unverified','confirmed','rejected')),
    reviewed_by         uuid REFERENCES public.users(id) ON DELETE SET NULL,
    reviewed_at         timestamptz,
    review_note         text NOT NULL DEFAULT '' CHECK (length(review_note) <= 1000),
    briefed_at          timestamptz,
    created_at          timestamptz NOT NULL DEFAULT now(),
    UNIQUE (company_id, fingerprint),
    FOREIGN KEY (company_id, watch_item_id)
        REFERENCES public.watch_items (company_id, id) ON DELETE CASCADE,
    CHECK (verification_status = 'unverified'
           OR (reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL))
);
CREATE INDEX IF NOT EXISTS idx_research_findings_company_status
    ON public.research_findings (company_id, verification_status, created_at DESC);

ALTER TABLE public.owner_goals ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.watch_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.research_findings ENABLE ROW LEVEL SECURITY;

REVOKE ALL ON public.owner_goals, public.watch_items, public.research_findings
    FROM PUBLIC, anon, authenticated, service_role;
GRANT SELECT, INSERT, UPDATE ON public.owner_goals, public.watch_items, public.research_findings
    TO service_role;

-- Defense in depth only: browser roles hold no table grant today. If a grant
-- is ever added, a row is visible only inside the caller's own company.
DROP POLICY IF EXISTS owner_goals_company_isolation ON public.owner_goals;
CREATE POLICY owner_goals_company_isolation ON public.owner_goals
    FOR SELECT TO authenticated
    USING (company_id = (auth.jwt() ->> 'company_id')::uuid);
DROP POLICY IF EXISTS watch_items_company_isolation ON public.watch_items;
CREATE POLICY watch_items_company_isolation ON public.watch_items
    FOR SELECT TO authenticated
    USING (company_id = (auth.jwt() ->> 'company_id')::uuid);
DROP POLICY IF EXISTS research_findings_company_isolation ON public.research_findings;
CREATE POLICY research_findings_company_isolation ON public.research_findings
    FOR SELECT TO authenticated
    USING (company_id = (auth.jwt() ->> 'company_id')::uuid);

COMMENT ON TABLE public.research_findings IS
'Background research results. UNVERIFIED until a person confirms; never used as fact before that. Source URL always kept.';
