# Finance AR canonical migration-source recovery (2026-11-19)

Source-only recovery of 46 distinct migration versions for isolated clean-replay testing.

Five files are exact GitHub source baselines corresponding to shared-main historical versions with missing SQL history; 40 are original one-block definitions recovered from shared-main Supabase migration history; one is the independently source-proven QBO token-refresh timestamp change. The manifest preserves provenance and content fingerprints.

The GitHub Actions workflow at .github/workflows/finance-canonical-local-replay.yml runs Supabase CLI v3 using only a disposable local Docker stack. It verifies the source, constructs a temporary local project, replays all files, compares public catalog counts and key QBO/RLS objects, resets the local stack and replays again.

No access tokens, customer table data, external provider calls, deployment secrets, or --remote commands are permitted. Do not point the workflow or these historical SQL files at a shared or production database. Historical SQL can include data-transforming statements.

This package DOES NOT repair the five NULL-SQL rows of shared-main migration metadata. Supabase migration repair changes tracking, not applied DDL. A separate, authenticated CLI v3 and independently approved history/rollback procedure are still required for remote reconciliation, followed by a fresh hosted branch and authenticated Owner QuickBooks sandbox tests. Production NO-GO.

Official docs: https://supabase.com/changelog/supabase-cli-v3 and https://supabase.com/docs/reference/cli/supabase-migration-repair

## Production mode of the post-setup security script

`hosted_post_replay_least_privilege.py --mode production` writes the one-time security setup for a new, empty production project (docs/DEPLOY_CHECKLIST.md Step A3, prerequisite 3). It only writes SQL; it never connects to a database. Applying it to production stays an owner-approved step.

- **Bound to one project.** The production ref must be typed twice: as `--project-ref` and in `EXPECTED_PRODUCTION_PROJECT_REF`. The disposable replay ref, the staging parent and every protected ref listed in `hosted_preflight.py` are always refused. The generated SQL also refuses to run unless the session sets `app.production_project_ref` to the same ref.
- **Before the first sign-up only.** It refuses to run if `auth.users` or `public.companies` has any row, or if any of the 46 canonical migrations is missing from `supabase_migrations.schema_migrations`.
- **What it changes.** The client API roles `anon` and `authenticated` lose all access to every public table and view, including tables later migrations create, because the apps call the backend API and never query tables directly. No role (including `service_role`) may `DELETE` from `companies`, `users` or `logistics_events`, and `service_role` loses `TRUNCATE` on every public table (the backend never truncates, and `TRUNCATE` skips row-level security). It installs the Supabase Auth token hook `secretary_internal.custom_access_token_hook(jsonb)`, executable only by `supabase_auth_admin`. It grants nothing to anyone else.
- **What it checks before committing.** Row-level security is on for every public table, the client roles reach nothing, `service_role` keeps the access the backend uses, and only the Auth service can run the hook. Any failure rolls the whole setup back.

CI applies it to the exact 56-file production set in a local stack and runs `test_production_least_privilege.sql`, which must fail before the setup and pass after it.
