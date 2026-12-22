-- Disposable PostgreSQL test for the outbound allowlist and feature-builder
-- recipe migrations (20261221120200, 20261221120300).
\set ON_ERROR_STOP on
BEGIN;
INSERT INTO public.companies (id, name) VALUES
    ('f1f1f1f1-0000-4000-8000-000000000001', '__recipe_a'),
    ('f2f2f2f2-0000-4000-8000-000000000002', '__recipe_b');

-- Allowlist values must be lowercase and of a known kind.
DO $t$
BEGIN
    BEGIN
        INSERT INTO public.outbound_recipient_allowlist (company_id, kind, value)
        VALUES ('f1f1f1f1-0000-4000-8000-000000000001', 'email', 'Buyer@X.test');
        RAISE EXCEPTION 'mixed-case allowlist value accepted';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
END
$t$;
INSERT INTO public.outbound_recipient_allowlist (company_id, kind, value)
VALUES ('f1f1f1f1-0000-4000-8000-000000000001', 'domain', 'supplier.test');

INSERT INTO public.automation_recipes (id, company_id, title, request_text, spec, recipe, recipe_sha256)
VALUES ('aaaa0000-0000-4000-8000-00000000000a', 'f1f1f1f1-0000-4000-8000-000000000001',
        'Low stock', 'tell me when stock is low', '{}', '{"version":1}', repeat('a', 64));

DO $t$
BEGIN
    -- Trust cannot be granted without an approver.
    BEGIN
        UPDATE public.automation_recipes SET trust_level = 'notify'
         WHERE id = 'aaaa0000-0000-4000-8000-00000000000a';
        RAISE EXCEPTION 'notify trust without approval accepted';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
    -- A preview cannot be filed under another company's recipe.
    BEGIN
        INSERT INTO public.automation_recipe_previews (company_id, recipe_id, recipe_sha256, status)
        VALUES ('f2f2f2f2-0000-4000-8000-000000000002', 'aaaa0000-0000-4000-8000-00000000000a',
                repeat('a', 64), 'succeeded');
        RAISE EXCEPTION 'cross-tenant preview accepted';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
END
$t$;

INSERT INTO public.automation_recipe_previews (company_id, recipe_id, recipe_sha256, status)
VALUES ('f1f1f1f1-0000-4000-8000-000000000001', 'aaaa0000-0000-4000-8000-00000000000a',
        repeat('a', 64), 'succeeded');
DO $t$
BEGIN
    BEGIN
        UPDATE public.automation_recipe_previews SET status = 'failed';
        RAISE EXCEPTION 'preview rewrite accepted';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        DELETE FROM public.automation_recipe_previews;
        RAISE EXCEPTION 'preview delete accepted';
    EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    IF has_table_privilege('authenticated', 'public.automation_recipes', 'UPDATE')
       OR has_table_privilege('authenticated', 'public.automation_recipes', 'INSERT')
       OR has_table_privilege('authenticated', 'public.outbound_recipient_allowlist', 'INSERT')
       OR has_table_privilege('service_role', 'public.automation_recipe_previews', 'UPDATE')
       OR has_table_privilege('service_role', 'public.automation_recipe_previews', 'DELETE')
       OR has_table_privilege('anon', 'public.automation_recipes', 'SELECT') THEN
        RAISE EXCEPTION 'over-broad grants on safety tables';
    END IF;
END
$t$;

SET LOCAL ROLE authenticated;
SET LOCAL request.jwt.claims = '{"company_id": "f2f2f2f2-0000-4000-8000-000000000002"}';
DO $t$
BEGIN
    IF EXISTS (SELECT 1 FROM public.automation_recipes)
       OR EXISTS (SELECT 1 FROM public.automation_recipe_previews)
       OR EXISTS (SELECT 1 FROM public.outbound_recipient_allowlist) THEN
        RAISE EXCEPTION 'safety tables leak across tenants';
    END IF;
END
$t$;
RESET ROLE;

-- Company erasure still cascades.
DELETE FROM public.companies WHERE id = 'f1f1f1f1-0000-4000-8000-000000000001';
ROLLBACK;
\echo 'outbound allowlist and feature-builder recipe checks passed'
