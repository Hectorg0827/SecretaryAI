-- Feature builder ("safe version"): plain-words requests become a structured
-- spec + a recipe in a restricted read-only DSL (app/feature_builder/dsl.py).
-- Recipes run as previews until they earn trust: N successful previews of the
-- exact recipe hash AND owner approval. Nothing here deploys code.

CREATE TABLE IF NOT EXISTS public.automation_recipes (
    id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id         UUID NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    title              TEXT NOT NULL CHECK (char_length(title) BETWEEN 1 AND 120),
    request_text       TEXT NOT NULL CHECK (char_length(request_text) BETWEEN 1 AND 1000),
    spec               JSONB NOT NULL,
    recipe             JSONB,
    recipe_sha256      TEXT CHECK (recipe_sha256 IS NULL OR recipe_sha256 ~ '^[0-9a-f]{64}$'),
    trust_level        TEXT NOT NULL DEFAULT 'preview_only'
                       CHECK (trust_level IN ('preview_only', 'notify', 'retired')),
    required_previews  INTEGER NOT NULL DEFAULT 3 CHECK (required_previews BETWEEN 1 AND 50),
    approved_by        UUID REFERENCES public.users(id) ON DELETE SET NULL,
    approved_at        TIMESTAMPTZ,
    created_by         UUID REFERENCES public.users(id) ON DELETE SET NULL,
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- A recipe can only be trusted when it exists and was approved by someone.
    CONSTRAINT automation_recipes_trust_requires_approval CHECK (
        trust_level <> 'notify'
        OR (recipe IS NOT NULL AND recipe_sha256 IS NOT NULL
            AND approved_by IS NOT NULL AND approved_at IS NOT NULL)
    ),
    CONSTRAINT automation_recipes_recipe_hash_pair CHECK (
        (recipe IS NULL) = (recipe_sha256 IS NULL)
    )
);
CREATE INDEX IF NOT EXISTS automation_recipes_company
    ON public.automation_recipes (company_id, created_at DESC);

CREATE TABLE IF NOT EXISTS public.automation_recipe_previews (
    id             UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    company_id     UUID NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    recipe_id      UUID NOT NULL REFERENCES public.automation_recipes(id) ON DELETE CASCADE,
    recipe_sha256  TEXT NOT NULL CHECK (recipe_sha256 ~ '^[0-9a-f]{64}$'),
    status         TEXT NOT NULL CHECK (status IN ('succeeded', 'failed')),
    output         JSONB,
    error          TEXT CHECK (error IS NULL OR char_length(error) <= 200),
    ran_by         UUID REFERENCES public.users(id) ON DELETE SET NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS automation_recipe_previews_recipe
    ON public.automation_recipe_previews (company_id, recipe_id, recipe_sha256, status);

-- A preview must belong to the same company as its recipe.
CREATE OR REPLACE FUNCTION public.automation_recipe_preview_guard()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog, public, pg_temp
AS $fn$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        IF TG_OP = 'DELETE' AND NOT EXISTS (
            SELECT 1 FROM public.automation_recipes r WHERE r.id = OLD.recipe_id) THEN
            RETURN OLD;  -- cascade from recipe/company deletion
        END IF;
        RAISE EXCEPTION 'recipe previews are append-only' USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM public.automation_recipes r
                    WHERE r.id = NEW.recipe_id AND r.company_id = NEW.company_id) THEN
        RAISE EXCEPTION 'preview company does not match recipe' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$fn$;
REVOKE EXECUTE ON FUNCTION public.automation_recipe_preview_guard() FROM PUBLIC;

DROP TRIGGER IF EXISTS automation_recipe_preview_guard ON public.automation_recipe_previews;
CREATE TRIGGER automation_recipe_preview_guard
    BEFORE INSERT OR UPDATE OR DELETE ON public.automation_recipe_previews
    FOR EACH ROW EXECUTE FUNCTION public.automation_recipe_preview_guard();

ALTER TABLE public.automation_recipes ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.automation_recipe_previews ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS automation_recipes_company_read ON public.automation_recipes;
CREATE POLICY automation_recipes_company_read ON public.automation_recipes
    FOR SELECT TO authenticated
    USING (company_id = ((auth.jwt() ->> 'company_id'))::uuid);
DROP POLICY IF EXISTS automation_recipe_previews_company_read ON public.automation_recipe_previews;
CREATE POLICY automation_recipe_previews_company_read ON public.automation_recipe_previews
    FOR SELECT TO authenticated
    USING (company_id = ((auth.jwt() ->> 'company_id'))::uuid);

REVOKE ALL ON TABLE public.automation_recipes, public.automation_recipe_previews
    FROM PUBLIC, anon, authenticated;
GRANT SELECT ON TABLE public.automation_recipes, public.automation_recipe_previews TO authenticated;

DO $grants$
DECLARE
    v_role TEXT;
BEGIN
    FOREACH v_role IN ARRAY ARRAY['service_role', 'secretary_runtime'] LOOP
        IF EXISTS (SELECT 1 FROM pg_catalog.pg_roles WHERE rolname = v_role) THEN
            EXECUTE pg_catalog.format(
                'REVOKE ALL ON TABLE public.automation_recipes, public.automation_recipe_previews FROM %I', v_role);
            EXECUTE pg_catalog.format(
                'GRANT SELECT, INSERT, UPDATE ON TABLE public.automation_recipes TO %I', v_role);
            EXECUTE pg_catalog.format(
                'GRANT SELECT, INSERT ON TABLE public.automation_recipe_previews TO %I', v_role);
        END IF;
    END LOOP;
END
$grants$;
