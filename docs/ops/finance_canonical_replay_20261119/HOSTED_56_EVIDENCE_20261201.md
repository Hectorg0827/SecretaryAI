# Hosted disposable 56-file production schema dry-run — evidence (2026-12-01)

- **Operator approval:** given in session on 2026-12-01 (*"approve running the 56-file production schema dry-run on a temporary throwaway Supabase preview database and deleting it immediately afterwards"*).
- **Target:** disposable preview branch `phase2-56file-dryrun-20261201` (`id=dcc6897b-0737-4fac-b585-16badfb71f81`, `project_ref=nekkxmkptxzlyzfkzbbq`, `with_data=false`, `persistent=false`, parent `xerktvdgjvjozvckjyfp`, **PostgreSQL 17.12 on x86_64-pc-linux-gnu**).
- **Transport:** `supabase db query --linked --project-ref nekkxmkptxzlyzfkzbbq` (Supabase Management API).

## Verification Results

| Step | Result |
|---|---|
| **Read-only preflight** | **PASS:** database `postgres`, PostgreSQL `17.12`, `0` public tables, `0` `auth.users`, exact `5` empty baseline rows (`20240101000000`, `20240601000000`, `20240901000000`, `20261017000000`, `20261017010000`) |
| **46-file canonical core replay (`01_canonical_46.sql`)** | **PASS:** single transaction committed; all `46` canonical versions populated with byte-exact SQL provenance; all `7` catalog MD5 fingerprints verified (`assert_schema.sql`) |
| **10 post-Nov-14 ordered migrations + roles (`02_post_canonical_56_and_roles.sql`)** | **PASS:** single transaction committed; all `56` ordered migrations recorded with byte-exact provenance (`recorded_migrations_with_provenance = 56`); `85` public tables created with **`85/85` Row-Level Security enabled** (`rls_tables = 85`) |
| **Least-privilege grants & client `TRUNCATE` revocation** | **PASS:** `client_truncate_grants = 0` across `PUBLIC`, `anon`, `authenticated`; `DELETE` on `public.companies` and `public.logistics_events` = `false` across `service_role`, `secretary_runtime`, and `secretary_registrar` |
| **`secretary_runtime` capability contract (`runtime_role_audit.py`)** | **PASS:** `rolsuper=false`, `rolbypassrls=false`, `rolcreaterole=false`, `rolcreatedb=false`, `rolreplication=false`, `member_of_other_role=false`, `owns_companies=false`, `owns_ledger=false`, `company_delete=false`, `company_truncate=false`, `ledger_delete=false`, `ledger_update=false`, `ledger_truncate=false`, `ledger_read=true`, `ledger_append=true` |
| **`secretary_registrar` & Auth hook contract (`test_registrar_privileges.sql`)** | **PASS:** `registrar_rpc_granted = true` (`secretary_registrar` only; non-registrar caller rejected with `42501`); `auth_hook_granted = true` (`supabase_auth_admin` only on `secretary_internal.custom_access_token_hook(jsonb)`) |
| **Post-run tenant/user residue** | **PASS:** `0` companies, `0` `public.users`, `0` `auth.users` |
| **Preview branch teardown (`phase2-56file-dryrun-20261201` / `nekkxmkptxzlyzfkzbbq`)** | **PASS:** Deleted on 2026-12-03 via `supabase branches delete phase2-56file-dryrun-20261201 --project-ref xerktvdgjvjozvckjyfp --yes`; verified `0` non-default preview branches remain on `xerktvdgjvjozvckjyfp` (`$0.00/hour` preview compute spend). |
