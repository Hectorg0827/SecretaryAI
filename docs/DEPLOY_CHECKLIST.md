# Deploy SecretaryAI (Lion BI) to Production — Owner's Click-by-Click Guide

**Updated 30 Nov 2026** against the unified default branch (`claude/secretaryai-tech-spec-lqBZj`).  
This replaces the 17 October checklist (which told you to paste 9 old SQL files by hand and use the master database password inside the app).

Everything below is written for a non-developer as numbered clicks. Each step says who does it:
- **[You]** — needs your login, payment card, password manager, or click.
- **[Claude]** — an AI engineering session runs the automated script for you.
- **[Both]** — Claude prepares or runs the check, and you approve or click.

> **Three golden safety rules:**
> 1. **Never turn `SecretaryAI-Staging` into production.** Build production fresh in its own Supabase project and its own Railway project.
> 2. **Never paste a password or secret key into chat.** Put keys directly into Supabase, Railway, or GitHub Secrets, and save a copy in your password manager.
> 3. **Never give the running app the master `postgres` login.** Production runs from day one with two restricted logins (`secretary_runtime` and `secretary_registrar`) that cannot delete companies or wipe audit ledgers.

---

## Before you start — what to have ready

| # | Item | Where to get it | Rough cost |
|---|---|---|---|
| 1 | **Domain name** (for example `secretaryai.com`) | Your domain registrar (Cloudflare, Namecheap, GoDaddy, etc.) | ~$10–50/yr |
| 2 | **Supabase Pro plan** (includes daily automatic backups) | `supabase.com` | ~$25/mo |
| 3 | **Railway account** with a card on file | `railway.app` | ~$15–30/mo |
| 4 | **Anthropic API key** (powers Lola) | `console.anthropic.com` → API Keys | Pay per use |
| 5 | **SendGrid verified sender + API key** (sends morning briefings) | `sendgrid.com` | Free tier to start |
| 6 | **QuickBooks Online Production keys** (`Client ID` + `Client Secret`) | `developer.intuit.com` → your app → **Production** keys | Free |
| 7 | **Stripe live keys** (only when charging cards; skip if starting with a free pilot) | `dashboard.stripe.com` → Developers → API keys (**Live mode**) | % per payment |

---

## Part A — Create and build the production database (Supabase)

### Step A1 — Create the new production project
1. **[You]** Go to **supabase.com** and sign in.
2. **[You]** Confirm your organization is on the **Pro** plan (left sidebar → **Billing**). Daily backups require Pro.
3. **[You]** Click **New project**:
   - **Name:** `SecretaryAI-Production` *(do not touch `SecretaryAI-Staging`)*
   - **Database Password:** click **Generate a password**, copy it into your password manager labeled `Supabase Master Admin Password (Migrations Only)`, and **do not use this password in Railway**.
   - **Region:** pick the region closest to your customers (for example **East US — North Virginia**).
   - Click **Create new project** and wait about 2 minutes until it says **Active**.
4. **[You]** Click **Project Settings** (gear icon at the bottom of the left sidebar) → **General**:
   - Copy the **Reference ID** (a 20-character lowercase code like `abcdefghijklmnpqrstu`). We call this `<PROD_REF>` below.
5. **[You]** Click **Project Settings → Database**:
   - Under **Connection string → Transaction pooler**, note the host name (it looks like `aws-0-us-east-1.pooler.supabase.com` on port `6543`). We call this `<POOLER_HOST>` below.
6. **[You]** Click **Project Settings → API** and keep this tab open for Part C. You will copy three values from here into Railway:
   - **Project URL** (`https://<PROD_REF>.supabase.co`)
   - **`anon` `public` key**
   - **`service_role` `secret` key** *(treat like a master password — server-only, never in browser/desktop/chat)*

### Step A2 — Dry-run the exact 56-file schema on a throwaway preview database first (Step 2.1)
> Needs the three prerequisites listed under Step A3 first.

Before touching `SecretaryAI-Production`, we prove the exact 56-file production schema on a throwaway Supabase preview branch (costs ~1–2 cents for a few minutes, then gets deleted):
1. **[Both]** In a Claude session, give approval to run the 56-file hosted dry-run on a temporary `with_data=false` preview branch and delete the preview branch immediately afterwards.
2. **[Claude]** Runs preflight, applies all **56 migration files** + the post-replay security setup + restricted role checks, confirms `0` errors and `85/85` Row-Level Security tables, and deletes the temporary branch (`$0.00/hr` ongoing cost).

### Step A3 — Build `SecretaryAI-Production` (Step 2.3)

> **Not ready yet — three pieces must be built and reviewed first** (each as its own small pull request). Until all three are merged, Steps A2 and A3 stop here:
> 1. **Restricted runtime login setup — built.** `backend/supabase/migrations/20261203030547_secretary_runtime_role.sql` creates `secretary_runtime` with login off. CI applies it twice and checks what it may do.
> 2. **Sign-up procedure as a real migration — built.** `backend/supabase/migrations/20261203031119_secretary_registrar_rpc.sql` creates `secretary_registrar` with login off. CI keeps it identical to the reviewed proposal.
> 3. **Production mode for the post-setup security script.** The Auth token hook `secretary_internal.custom_access_token_hook(jsonb)` and the `TRUNCATE`/`DELETE` revocations come from `docs/ops/finance_canonical_replay_20261119/hosted_post_replay_least_privilege.py`, which today only has `finance-uat` and `rls-acceptance` modes. It needs a reviewed production mode.

Once Step A2 passes and the three pieces above are merged:
1. **[Both]** Give Claude your `<PROD_REF>` (the 20-character ID — **not** any password) and explicitly say in that session: *"I approve building the empty production database `<PROD_REF>` with the 56-file production schema."*
2. **[Claude]** Runs the **empty-database check** first (refuses to proceed unless there are `0` tables and `0` users).
3. **[Claude]** Applies the **exact 56-file production migration list** (listed below) plus the post-setup security rules:
   - Enables Row-Level Security (`ENABLE ROW LEVEL SECURITY`) on all **85** public tables.
   - Removes `TRUNCATE` from `PUBLIC`, `anon`, and `authenticated` across all public tables.
   - Removes `DELETE` on `public.companies`, `public.users`, and `public.logistics_events` from `PUBLIC`, `anon`, `authenticated`, and `service_role`.
   - Installs the Supabase Auth token hook `secretary_internal.custom_access_token_hook(jsonb)` using the production mode of `hosted_post_replay_least_privilege.py` (prerequisite 3), and the private sign-up procedure `secretary_internal.register_owner_atomic(text, text, text, text)` from its versioned migration (prerequisite 2).
   - Creates the two restricted roles (`secretary_runtime` from prerequisite 1, `secretary_registrar` from prerequisite 2) with login disabled until you set their passwords in the next click.
4. **[You]** Set the two restricted app passwords yourself (so Claude never sees them):
   - Generate **two** separate strong random passwords in your password manager (letters + numbers only avoids URL-encoding mistakes):
     - `RUNTIME_DB_PASSWORD` (for `secretary_runtime`)
     - `REGISTRAR_DB_PASSWORD` (for `secretary_registrar`)
   - In Supabase (`SecretaryAI-Production`) → left sidebar → **SQL Editor** → **New query**, paste the two lines below, put your two generated passwords inside the single quotes, and click **Run**:
     ```sql
     ALTER ROLE secretary_runtime WITH LOGIN PASSWORD 'PASTE_RUNTIME_DB_PASSWORD_HERE';
     ALTER ROLE secretary_registrar WITH LOGIN PASSWORD 'PASTE_REGISTRAR_DB_PASSWORD_HERE';
     ```
   - Delete that SQL Editor tab afterwards so the passwords aren't sitting on screen.
5. **[You]** Turn on the Supabase Auth Company-ID Hook:
   - In Supabase left sidebar, click **Authentication → Hooks (Beta)**.
   - Next to **Customize Access Token (JWT) Claims**, click **Enable hook**.
   - Select **Postgres Function**, schema **`secretary_internal`**, function **`custom_access_token_hook`**, and click **Save**.
6. **[Claude]** Re-runs the read-only safety verification to confirm all **85** tables have Row-Level Security on, client `TRUNCATE` is `0`, `companies` / `logistics_events` `DELETE` is `0`, and both restricted roles have zero admin privileges.

### Exact 56-file production migration manifest (for audit reference — do not paste by hand)
A new database first receives **one exact, version-ordered 56-file set**, and then the newer files listed in point 3. The 56 are listed here (verified automatically in GitHub Actions workflow `.github/workflows/finance-canonical-local-replay.yml`):

1. **46 Canonical Core Migrations** (`docs/ops/finance_canonical_replay_20261119/migrations/`, verified by `materialize.py` SHA-1/MD5 provenance):
   - `20240101000000_initial_schema.sql`
   - `20240601000000_v2_additions.sql`
   - `20240901000000_v3_integrations.sql`
   - `20261017000000_connector_install_secret_digest.sql`
   - `20261017010000_stock_ledger.sql`
   - `20261024041419_secretaryai_v6_purchasing_receiving.sql`
   - `20261024041432_secretaryai_v7_purchasing_evidence.sql`
   - `20261024041434_secretaryai_v8_evidence_integrity.sql`
   - `20261024041436_secretaryai_v9_malware_review.sql`
   - `20261024041442_secretaryai_v10_agent_execution_ledger.sql`
   - `20261024041444_secretaryai_v11_atomic_agent_execution_claims.sql`
   - `20261024041446_secretaryai_v12_dedicated_execution_role.sql`
   - `20261024041453_secretaryai_v13_atomic_durable_draft_approval.sql`
   - `20261024041455_secretaryai_v14_immutable_approved_email_payload.sql`
   - `20261024041457_secretaryai_v15_staging_email_allowlist_claim.sql`
   - `20261024041616_secretaryai_v16_trigger_function_search_paths.sql`
   - `20261024050017_secretaryai_legacy_draft_expiry_secure.sql`
   - `20261024050020_secretaryai_legacy_ingested_file_hash.sql`
   - `20261024050021_secretaryai_legacy_reports_tenant_read_only.sql`
   - `20261024050023_secretaryai_legacy_memory_tenant_read_only.sql`
   - `20261024050032_secretaryai_legacy_feed_events_tenant_read_only.sql`
   - `20261024050034_secretaryai_legacy_workflows_tenant_read_only.sql`
   - `20261024050036_secretaryai_legacy_connector_fields.sql`
   - `20261024050041_secretaryai_legacy_conductor_end_user.sql`
   - `20261024050559_secretaryai_staging_billing_backend_only.sql`
   - `20261024050601_secretaryai_staging_compliance_tenant_read_only.sql`
   - `20261024050603_secretaryai_staging_hardened_ingestion_queues.sql`
   - `20261024050605_secretaryai_staging_hardened_computer_use_queue.sql`
   - `20261024051615_secretaryai_staging_phase1_private_control_plane.sql`
   - `20261024051620_secretaryai_staging_phase4_capability_routes.sql`
   - `20261024051622_secretaryai_staging_procurement_cycles_read_only.sql`
   - `20261024051624_secretaryai_staging_qbo_token_expiry.sql`
   - `20261024051626_secretaryai_staging_private_morning_briefings.sql`
   - `20261102092256_secretaryai_stripe_billing_safety.sql`
   - `20261102232409_billing_checkout_historical_invoice_safety.sql`
   - `20261103022426_onboarding_audit_consistency.sql`
   - `20261106030900_qbo_token_refresh_timestamp.sql`
   - `20261108034956_provisional_purchasing_cost_assessments.sql`
   - `20261111005641_logistics_journey.sql`
   - `20261111005840_lola_core.sql`
   - `20261111010558_gate6b_finance_department_roles.sql`
   - `20261112043411_lola_conversation_owner_rls_staging.sql`
   - `20261114033708_lola_employee_private_intelligence.sql`
   - `20261114041719_lola_whatsapp_consent_and_ownership.sql`
   - `20261114162323_pricing_pricebook_cost_basis_staging_20261114.sql`
   - `20261114163243_pricing_pricebook_fk_indexes_staging_20261114.sql`
2. **10 Post-Nov-14 Ordered Migrations** (kept in strict timestamp order so future `v1.1` migrations apply cleanly without version gaps):
   - `backend/supabase/migrations/20261114230000_logistics_events_service_delete_revoke.sql`
   - `backend/supabase/migrations/20261115000000_compliance_atomic_policy_audit.sql`
   - `backend/supabase/migrations/20261115010000_compliance_price_posting_rulebook.sql`
   - `backend/supabase/migrations/20261115020000_price_posting_human_attestation.sql`
   - `backend/supabase/migrations/20261115030000_price_posting_preparation_ledger.sql`
   - `supabase/migrations/20261115030500_lock_trigger_function_search_path.sql`
   - `backend/supabase/migrations/20261115040000_price_posting_specific_policy_guard.sql`
   - `backend/supabase/migrations/20261115050000_price_posting_accounting_observations.sql`
   - `backend/supabase/migrations/20261115060000_price_posting_capture_bindings.sql`
   - `supabase/migrations/20261129130000_product_brand_overrides.sql` *(powers brand grouping in the v1 Insights YoY Sales Report)*
3. **35 newer files** (applied after the set above, in this order; `backend/tests/test_deploy_guide_is_complete.py` fails when one is missing here):
   - `backend/supabase/migrations/20261221010000_lola_alert_actions_learning.sql`
   - `backend/supabase/migrations/20261221020000_owner_goals_watch_research.sql`
   - `backend/supabase/migrations/20261221030000_alert_delivery_channels.sql`
   - `backend/supabase/migrations/20261221040000_user_preferred_language.sql`
   - `backend/supabase/migrations/20261221050000_finance_planning_settings.sql`
   - `backend/supabase/migrations/20261221060000_pricing_integrity_inputs.sql`
   - `backend/supabase/migrations/20261221070000_logistics_company_delete_restrict.sql`
   - `backend/supabase/migrations/20261221071000_import_inventory_traceability.sql`
   - `backend/supabase/migrations/20261221080000_sales_ops.sql`
   - `backend/supabase/migrations/20261221090000_compliance_department.sql`
   - `backend/supabase/migrations/20261221090100_compliance_rulebook_seed.sql`
   - `backend/supabase/migrations/20261221100000_email_communications.sql`
   - `backend/supabase/migrations/20261221110000_department_staff_roles.sql`
   - `backend/supabase/migrations/20261221110100_team_workspace.sql`
   - `backend/supabase/migrations/20261221120000_automation_kill_switch.sql`
   - `backend/supabase/migrations/20261221120100_tamper_evident_action_log.sql`
   - `backend/supabase/migrations/20261221120200_outbound_recipient_allowlist.sql`
   - `backend/supabase/migrations/20261221120300_feature_builder_recipes.sql`
   - `backend/supabase/migrations/20261221120400_atomic_kill_switch_change.sql`
   - `backend/supabase/migrations/20261221130000_team_link.sql`
   - `backend/supabase/migrations/20261221140000_brand_portfolio_intelligence.sql`
   - `backend/supabase/migrations/20261221150000_pricing_tiers_and_entitlements.sql`
   - `backend/supabase/migrations/20261221150100_company_industry_module.sql`
   - `backend/supabase/migrations/20261222160000_pricing_update_2026_12_22.sql`
   - `backend/supabase/migrations/20261222170000_sales_order_channel.sql`
   - `backend/supabase/migrations/20261222190000_connector_registration_codes.sql`
   - `backend/supabase/migrations/20261222200000_approved_draft_email_delivery.sql`
   - `backend/supabase/migrations/20261224100000_pricing_autopilot.sql`
   - `backend/supabase/migrations/20261224110000_supplier_bill_backs.sql`
   - `backend/supabase/migrations/20261224120000_ai_usage.sql`
   - `backend/supabase/migrations/20261224121000_drafts_can_expire.sql`
   - `backend/supabase/migrations/20261224130000_user_email_verification.sql`
   - `backend/supabase/migrations/20261228100000_google_meet_connections.sql`
   - `backend/supabase/migrations/20261228140000_mail_center.sql` (after email communications, before the API, worker and Beat rollout). Monitoring starts off. See [email acceptance checks](mail-center.md).
   - `backend/supabase/migrations/20261228160000_lola_assignments.sql` before deploying the API, worker, Beat and web client. On staging, confirm a chat proposal on Home as a manager and verify a scheduled check within 15 minutes with a connected test company. Verify that pausing prevents further checks and that sales reps cannot access assignments. To roll back, stop the schedule and revert all four services together. Retain the tables for recovery. Test personal default isolation and a conditional investigation with synthetic inputs. Test the settlement RPC on a disposable database with synthetic claim and credit records. Verify exactly one settlement and audit event after replay. Do not post a live settlement during deployment.
   - `backend/supabase/migrations/20261230100000_order_entry.sql` (after sales ops). Gathering starts off.
   - `backend/supabase/migrations/20261230230000_field_sales.sql` (apply before the server update; the Field sales tab needs it).
   - `backend/supabase/migrations/20261231100000_bill_back_requests.sql` (after supplier bill backs). Reading and sending start off.
   - `backend/supabase/migrations/20261231210000_report_studio.sql` (before the server update). Only owners can open a report until they choose who else may.
   - `backend/supabase/migrations/20261231220000_supplier_orders.sql` (before the server update). Sending starts off, and also needs `QUICKBOOKS_SUPPLIER_ORDERS_ENABLED` on the server.
   - `backend/supabase/migrations/20270101010000_field_order_routing.sql` (after order entry, before updating API and web; existing companies default to queue; validate no email or QuickBooks writes without approval).
   - `backend/supabase/migrations/20270101020000_field_prospecting.sql` (after field order routing; service-role-only license catalog. No NJ records are seeded; confirm browser roles denied and empty/stale sources do not produce prospects).
   - `backend/supabase/migrations/20270102010000_field_day_plan.sql` (after field prospecting; lets `field_settings` hold rep goals and day plans. Safe before or after the app update: until it runs, saving a goal or a plan says it was not saved).
   - `backend/supabase/migrations/20270103010000_sales_copy.sql` (any time after the base schema; makes the empty tables for the saved sales copy. Safe before or after the app update: nothing uses them yet. See `docs/sales-copy.md`).
   - `backend/supabase/migrations/20270102090000_compliance_market_access.sql` (after the compliance department migration, before the API/web update). Verify `compliance_market_access_ready` as service role and run `scripts/test_compliance_market_access.sql` on a disposable staging database; inspect transaction rollback, permissions, renewal calendar and audit receipts. No government submissions occur.
   - `backend/supabase/migrations/20270102100000_compliance_operational_controls.sql` (after market access, order queue, compliance recalls, and lot ledger; before deploying API/worker/web). Verify the recall scope, allocation and dispatch triggers, run `scripts/test_compliance_operational_controls.sql` on a disposable database, and test authenticated staging role boundaries and both failure and success paths. No physical shipment or agency filing occurs. See `docs/ops/lionbi-operational-compliance-rollout-20270102.md`.
   - `backend/supabase/migrations/20261231200000_browser_roles_read_only.sql` (always last: it covers every table above it). Safe to run twice.
4. **Private Registration Procedure** (the versioned migration from Step A3 prerequisite 2, kept identical to `docs/compliance/sql-proposals/registrar_rpc_REVIEW_ONLY.sql`):
   - Installs `secretary_internal.register_owner_atomic(text, text, text, text)` callable only by `secretary_registrar`.

---

## Part B — Create the 5 production services (Railway)

> **Already done (checked 2026-12-23).** `SecretaryAI-Production` has all five services online. They follow the default branch, so **merging a pull request updates the live server automatically**, without waiting for GitHub's checks. Apply any database migration a change needs before merging it.

Production runs **five** services inside one new Railway project: **Redis**, **Server (`api`)**, **Background Worker (`worker`)**, **Scheduler (`beat`)**, and **Website (`web`)**.

1. **[You]** Go to **railway.app**, sign in, and confirm a payment card is attached (**Workspace Settings → Billing**).
2. **[You]** Click **New Project → Empty Project**. Rename the project at the top left to **`SecretaryAI-Production`**.
3. **[You]** **Service 1 — Redis:**
   - Click **+ Create → Database → Add Redis**.
   - Click the new **Redis** card → **Settings**: confirm a **Volume** is attached under **Volumes** and persistence (`--appendonly yes`) is active so logged-out sessions stay revoked across restarts.
4. **[You]** **Service 2 — Server (`api`):**
   - Click **+ Create → GitHub Repo → `Hectorg0827/SecretaryAI`**.
   - Click the new service card → **Settings**:
     - Rename the service to **`api`**.
     - **Source → Branch:** `claude/secretaryai-tech-spec-lqBZj`
     - **Source → Root Directory:** `backend`
     - Leave **Custom Start Command** empty (Railway uses `backend/Dockerfile` automatically).
     - **Networking → Public Networking:** click **Generate Domain** (and in Part D you will attach `api.<your-domain>` here).
5. **[You]** **Service 3 — Background Worker (`worker`):**
   - Click **+ Create → GitHub Repo → `Hectorg0827/SecretaryAI`** again.
   - Click the card → **Settings**:
     - Rename the service to **`worker`**.
     - **Source → Branch:** `claude/secretaryai-tech-spec-lqBZj`
     - **Source → Root Directory:** `backend`
     - **Deploy → Custom Start Command:**
       ```
       celery -A celery_app worker --loglevel=info --concurrency=2
       ```
     - **Do not** generate a public domain for `worker`.
6. **[You]** **Service 4 — Scheduler (`beat`)** *(do not skip — this triggers the morning briefing, weekdays at 6 AM in each company's own time zone)*:
   - Click **+ Create → GitHub Repo → `Hectorg0827/SecretaryAI`** a third time.
   - Click the card → **Settings**:
     - Rename the service to **`beat`**.
     - **Source → Branch:** `claude/secretaryai-tech-spec-lqBZj`
     - **Source → Root Directory:** `backend`
     - **Deploy → Custom Start Command:**
       ```
       celery -A celery_app beat --loglevel=info
       ```
     - **Deploy → Replicas:** keep at **`1`** (never run more than 1 scheduler).
     - **Do not** generate a public domain for `beat`.
7. **[You]** **Service 5 — Website (`web`):**
   - Click **+ Create → GitHub Repo → `Hectorg0827/SecretaryAI`** a fourth time.
   - Click the card → **Settings**:
     - Rename the service to **`web`**.
     - **Source → Branch:** `claude/secretaryai-tech-spec-lqBZj`
     - **Source → Root Directory:** `frontend`
     - Leave **Custom Start Command** empty (Railway uses `frontend/Dockerfile` automatically).
     - **Networking → Public Networking:** click **Generate Domain** (and in Part D you will attach `app.<your-domain>` here).

---

## Part C — Paste settings and secret keys (Railway Variables)

> **Tip to avoid pasting 3 times:** In Railway `SecretaryAI-Production`, click **Project Settings → Shared Variables**, add the backend variables below once, and share them with **`api`**, **`worker`**, and **`beat`** (do **not** share backend secrets with **`web`**). The two sign-up variables in table 2 go on **`api` only** — never in Shared Variables.

### 1. Variables for **`api`**, **`worker`**, and **`beat`**

#### Core security & database (least-privilege — never use `postgres`)
| Variable | Exact value to enter | Where it comes from |
|---|---|---|
| `SECRET_KEY` | A fresh 64-character random hex string | Generate locally or in your password manager (at least 32 characters) |
| `ENCRYPTION_KEY` | A **second, different** 64-character random hex string | Must be at least 32 characters and **different** from `SECRET_KEY` |
| `DEBUG` | `false` | Type `false` |
| `SECRETARYAI_DEPLOYMENT_ENV` | `production` | Type `production` |
| `SECRETARYAI_EXPECTED_SUPABASE_PROJECT_REF` | `<PROD_REF>` | The 20-character Supabase Reference ID from Part A Step A1.4 |
| `SUPABASE_URL` | `https://<PROD_REF>.supabase.co` | Supabase → Project Settings → API → Project URL |
| `SUPABASE_ANON_KEY` | `eyJ...` | Supabase → Project Settings → API → `anon` `public` |
| `SUPABASE_SERVICE_ROLE_KEY` | `eyJ...` | Supabase → Project Settings → API → `service_role` `secret` |
| `DATABASE_URL` | `postgresql://secretary_runtime.<PROD_REF>:RUNTIME_DB_PASSWORD@<POOLER_HOST>:6543/postgres` | Restricted runtime login from Part A Step A3.4 (never `postgres`) |
| `SECRETARYAI_ENFORCE_RUNTIME_DB_ROLE_AUDIT` | `true` | Verifies at startup that `DATABASE_URL` cannot bypass RLS or delete companies |
| `REDIS_URL` | `${{Redis.REDIS_URL}}` | Type literally with braces — Railway fills in your Redis URL |
| `ANTHROPIC_API_KEY` | `sk-ant-api03-...` | `console.anthropic.com` → API Keys |

#### Sign-up login — **`api` service only** (not `worker`, not `beat`)
Only the website's sign-up page uses this login. Keeping it off `worker` and `beat` means a problem in a background job can't create accounts.
1. **[You]** In Railway, click the **`api`** service → **Variables** → **New Variable**, and add these two (do not add them to Shared Variables):

| Variable | Exact value to enter | Where it comes from |
|---|---|---|
| `SECRETARYAI_RESTRICTED_REGISTRAR_ENABLED` | `true` | Routes sign-ups through the restricted sign-up login |
| `SECRETARYAI_REGISTRAR_DATABASE_URL` | `postgresql://secretary_registrar.<PROD_REF>:REGISTRAR_DB_PASSWORD@<POOLER_HOST>:6543/postgres` | Restricted sign-up login from Part A Step A3.4 |

The app refuses to start in production with the sign-up login switched on unless `SECRETARYAI_ENFORCE_RUNTIME_DB_ROLE_AUDIT` is `true`, and it only talks to the sign-up login over an encrypted connection.

#### Approve-and-send login — **`api` and `worker`** (not `beat`)
`api` uses it to approve customer replies, purchase orders and payment reminders; `worker` uses it to send them. Without it, clicking **Approve** on one of these shows an error and the draft stays pending.
1. **[You]** In your password manager, generate a new password (letters and numbers only).
2. **[You]** In Supabase (production) → **SQL Editor** → **New query**, run this with your password inside the quotes, then delete the query:
   ```sql
   ALTER ROLE secretary_executor WITH LOGIN PASSWORD 'PASTE_EXECUTOR_DB_PASSWORD_HERE';
   ```
3. **[You]** In Railway, click **`worker`** → **Variables** → **New Variable**, and add the one below. Then do the same on **`api`**. Do not add it to Shared Variables:

| Variable | Exact value to enter |
|---|---|
| `SECRETARYAI_EXECUTION_DATABASE_URL` | `postgresql://secretary_executor.<PROD_REF>:EXECUTOR_DB_PASSWORD@<POOLER_HOST>:5432/postgres?sslmode=require` |

4. **[You]** Emails are sent only when both switches below are on. Add them to **`worker`** when you are ready for real emails to go out. Until then approved emails wait in line and nothing is lost:

| Variable | Exact value to enter |
|---|---|
| `SECRETARYAI_EMAIL_DELIVERY_MODE` | `live` |
| `SECRETARYAI_LIVE_EMAIL_DELIVERY_APPROVED` | `1` |

`SECRETARYAI_DEPLOYMENT_ENV` must also be `production` on **`worker`**.

Use port `5432` (Supabase's session pooler), not `6543`: this connection uses prepared statements, which the transaction pooler doesn't support.

#### Web addresses & version 1 module switches
| Variable | Exact value to enter | Why |
|---|---|---|
| `FRONTEND_URL` | `https://app.<your-domain>` | Used after QuickBooks OAuth finishes, and for the links in password reset and team invitation emails. Enter only the address, with nothing after the domain |
| `CORS_ORIGINS` | `https://app.<your-domain>,tauri://localhost,http://tauri.localhost` | Allows only your website and the desktop app to call the API. `tauri://localhost` is the Mac app and `http://tauri.localhost` is the Windows app; without them the desktop app can't sign in |
| `LOGISTICS_ENABLED` | `false` | Switched off in v1 (`docs/ACTION_PLAN_TO_LAUNCH.md` Step 0A.1 / 1.6) |
| `COMPLIANCE_ENABLED` | `false` | Switched off in v1 pending legal sign-off |
| `COMPUTER_USE_ENABLED` | `false` | Switched off in v1 (Issue #53) |
| `SECRETARYAI_EMERGENCY_STOP` | `false` | Platform-wide kill switch: set to `true` and restart the API and worker to stop ALL automation for EVERY company at once (reads keep working). Each company also has its own Stop button in Settings → Stop automation. |
| `SECRETARYAI_AR_PAYMENT_PREVIEW_ENABLED` | `false` | Staging-only preview stays off in production |

#### Briefing emails (SendGrid — Launch Check 7)
| Variable | Exact value to enter |
|---|---|
| `SENDGRID_API_KEY` | Your SendGrid API key (`SG....`) |
| `FROM_EMAIL` | Your verified sender email in SendGrid (for example `briefings@<your-domain>`) |

#### Password reset and team invitation emails
| Variable | Exact value to enter |
|---|---|
| `SECRETARYAI_INVITE_DELIVERY_ENABLED` | `true` |

Set it on **`api`**. It uses the same email key and sender as above. Until it is `true`, "Forgot password" says reset emails are not switched on yet, and invitations are refused. Each company can send 20 invitations a day. `SECRETARYAI_INVITE_EMAIL_RECIPIENT` is for staging only; leave it out here.

#### Microsoft Outlook (optional)
| Variable | Exact value to enter |
|---|---|
| `MS_CLIENT_ID` | Microsoft Entra → App registrations → your app → Application (client) ID |
| `MS_CLIENT_SECRET` | Same app → Certificates & secrets → the secret **Value** |
| `MS_REDIRECT_URI` | `https://api.<your-domain>/auth/outlook/callback` *(must match the Entra app character-for-character)* |

Set all three together on **`api`** and **`worker`**: the server refuses to start with only some of them.

#### QuickBooks Online Production (Launch Check 6)
| Variable | Exact value to enter |
|---|---|
| `INTUIT_CLIENT_ID` | Intuit Developer Portal → your app → **Production** Client ID |
| `INTUIT_CLIENT_SECRET` | Intuit Developer Portal → your app → **Production** Client Secret |
| `INTUIT_REDIRECT_URI` | `https://api.<your-domain>/auth/qbo/callback` *(must match Intuit portal character-for-character)* |
| `INTUIT_ENVIRONMENT` | `production` |
| `INTUIT_WEBHOOK_VERIFIER_TOKEN` | Intuit Developer Portal → Webhooks → Verifier Token |

**[You]** In `developer.intuit.com` → your app → **Keys & credentials (Production) → Redirect URIs**, add `https://api.<your-domain>/auth/qbo/callback` and click **Save**.

#### QuickBooks Desktop (optional)
| Variable | Exact value to enter |
|---|---|
| `CONDUCTOR_API_KEY` | Conductor dashboard → your project → API keys → **Secret key** (`sk_...`) |
| `CONDUCTOR_PUBLISHABLE_KEY` | Same page → **Publishable key** (`pk_...`) |

Set both on **`api`** and **`worker`**. QuickBooks Desktop setup cannot start without both.

#### Billing (Stripe — Launch Checks 8 & 9)
Choose **one** of these two modes depending on your Decision `0A.3`:

- **Option 1 — Paid from day one (`BILLING_ENABLED=true`):**
  | Variable | Exact value to enter |
  |---|---|
  | `BILLING_ENABLED` | `true` |
  | `STRIPE_SECRET_KEY` | `sk_live_...` (Stripe Dashboard → Live mode → Developers → API keys) |
  | `STRIPE_PUBLISHABLE_KEY` | `pk_live_...` (same page) |
  | `STRIPE_WEBHOOK_SECRET` | `whsec_...` (Stripe Dashboard → Developers → Webhooks → Add endpoint `https://api.<your-domain>/api/billing/webhook` → Signing secret) |
  | `STRIPE_PRICE_STARTER_MONTHLY` | `price_...` (Stripe Dashboard → Product catalog → Starter → the monthly price → copy the Price ID) |
  | `STRIPE_PRICE_STARTER_YEARLY` | `price_...` (Stripe Dashboard → Product catalog → Starter → the yearly price → copy the Price ID) |
  | `STRIPE_PRICE_PROFESSIONAL_MONTHLY` | `price_...` (Stripe Dashboard → Product catalog → Professional → the monthly price → copy the Price ID) |
  | `STRIPE_PRICE_PROFESSIONAL_YEARLY` | `price_...` (Stripe Dashboard → Product catalog → Professional → the yearly price → copy the Price ID) |
  | `STRIPE_PRICE_ENTERPRISE_MONTHLY` | `price_...` (Stripe Dashboard → Product catalog → Enterprise → the monthly price → copy the Price ID) |
  | `STRIPE_PRICE_ENTERPRISE_YEARLY` | `price_...` (Stripe Dashboard → Product catalog → Enterprise → the yearly price → copy the Price ID) |
  
  Without the six `STRIPE_PRICE_...` settings nobody can buy a plan. Set everything in this table on **`api`** and **`worker`**.

- **Option 2 — Free pilot for first 1–3 friendly importers (`BILLING_ENABLED=false`):**
  | Variable | Exact value to enter |
  |---|---|
  | `BILLING_ENABLED` | `false` *(turns off the paywall intentionally; switch to Option 1 before finishing Checks 8 & 9)* |

---

### 2. Variable for **`web`** (the Website service only)
Click the **`web`** card in Railway → **Variables**, and add **only this one variable** (never put database or Stripe secret keys on `web`):

| Variable | Exact value to enter |
|---|---|
| `API_UPSTREAM` | `https://api.<your-domain>` *(no trailing slash)* |

---

## Part D — Connect your web address, prove it works, set alerts & test restore

### Step D1 — Point your domain name (Step 2.6)
1. **[You]** In Railway → click **`api`** → **Settings → Networking → + Custom Domain** → type `api.<your-domain>`. Railway shows a **CNAME** target.
2. **[You]** In Railway → click **`web`** → **Settings → Networking → + Custom Domain** → type `app.<your-domain>`. Railway shows a second **CNAME** target.
3. **[You]** Sign in to your domain seller → **DNS Settings** → add both **CNAME** records (`api` and `app`). Wait 5–15 minutes until both show a green checkmark in Railway.

### Step D2 — Prove the server and website are alive (Step 2.7 / Check 1)
1. **[You]** Open a private/incognito browser window and visit `https://api.<your-domain>/health`. Confirm you see:
   ```json
   {"status":"ok","version":"1.0.6","checks":{"redis":"ok","db":"ok"}}
   ```
2. **[You]** Visit `https://app.<your-domain>` and confirm the sign-in screen loads cleanly without padlock warnings.
3. **[Both]** Ask Claude (or run on your Mac Terminal) to execute the full smoke test:
   ```bash
   bash scripts/smoke_test.sh https://api.<your-domain>
   ```
   When it prints **`RESULT: GREEN`**, **Launch Check 1 is complete**.

### Step D3 — Turn on the downtime alert and test it (Step 2.8 / Check 15)
1. **[You]** Create a free uptime monitor (for example **Better Stack Uptime** or **UptimeRobot**) watching `https://api.<your-domain>/health` every 1 minute, sending alerts to your email and phone SMS.
2. **[Both]** Test it once on purpose: in Railway → **`api`** → **Deployments** → click the three dots (`⋯`) on the active deployment → **Pause** (or temporarily stop), wait ~2 minutes until the alert email/text arrives on your phone, then immediately click **Resume / Redeploy** and confirm `https://api.<your-domain>/health` returns `"status":"ok"`. **Launch Check 15 is complete.**

### Step D4 — Run the backup-restore drill while empty and cheap (Step 2.9 / Check 14)
1. **[Both]** Follow `docs/BACKUP_RESTORE.md`: restore a production backup into a temporary throwaway project, compare the table/record counts, delete the temporary copy, and record the timestamped proof in `docs/BACKUP_DRILL_EVIDENCE.md`. **Launch Check 14 is complete.**

---

## Part E — Build and publish signed desktop installers (Phase 3)

Only run Part E **after Part D prints `RESULT: GREEN`**, because `https://api.<your-domain>` gets baked permanently into the Mac and Windows installers.

### Step E1 — Add build variables on GitHub (Step 3.2)
1. **[You]** Open `https://github.com/Hectorg0827/SecretaryAI` → **Settings → Secrets and variables → Actions → Variables** tab.
2. **[You]** Click **New repository variable** for each of these four values:
   | Variable name | Value |
   |---|---|
   | `API_URL` | `https://api.<your-domain>` *(no trailing slash — required)* |
   | `APP_URL` | `https://app.<your-domain>` *(no trailing slash)* |
   | `SUPABASE_URL` | `https://<PROD_REF>.supabase.co` |
   | `SUPABASE_ANON_KEY` | Your production `anon` `public` key |

### Step E2 — Add code-signing secrets on GitHub (Step 3.1)
1. **[You]** Stay on **Settings → Secrets and variables → Actions**, switch to the **Secrets** tab, and click **New repository secret** for each signing credential once your Apple and Windows certificates arrive (details in `docs/RELEASE_RUNBOOK.md`):
   - **Mac signing & notarization (`6` secrets):** `APPLE_CERTIFICATE`, `APPLE_CERTIFICATE_PASSWORD`, `APPLE_SIGNING_IDENTITY`, `APPLE_ID`, `APPLE_PASSWORD`, `APPLE_TEAM_ID`
   - **Windows signing (`3` secrets):** `WINDOWS_CERTIFICATE`, `WINDOWS_CERTIFICATE_PASSWORD`, `WINDOWS_CERTIFICATE_THUMBPRINT`
   - **Auto-updater signing (`2` secrets):** `TAURI_SIGNING_PRIVATE_KEY`, `TAURI_SIGNING_PRIVATE_KEY_PASSWORD`

### Step E3 — Build, check, and publish the release (Steps 3.3–3.5 / Checks 2, 3, 4, 12)
1. **[You]** On GitHub, click **Actions** → **Release Desktop App** (left sidebar) → **Run workflow** (right side):
   - **Use workflow from:** `claude/secretaryai-tech-spec-lqBZj`
   - **Release version tag:** `v1.0.7` *(make sure `/VERSION` matches first if bumping)*
   - Click the green **Run workflow** button and wait ~20–30 minutes.
2. **[You]** Click **Releases** on the repository home page, open the new **Draft** release, and confirm all **4 installer files** are attached:
   - `*_x64-setup.exe` (Windows standard installer)
   - `*_x64_en-US.msi` (Windows IT installer)
   - `*_aarch64.dmg` (Mac Apple Silicon — M1/M2/M3/M4)
   - `*_x64.dmg` (Mac Intel)
3. **[You]** Click **Edit** on the draft → scroll down → click **Publish release** *(publishing freezes the files permanently)*.
4. **[You]** Open the public release page in an incognito window (signed out of GitHub) and download one installer (**Launch Check 2**).
5. **[Both]** Install on a clean Windows PC and a clean Mac, record your screen confirming zero security warnings, open the app, and sign in (**Launch Checks 3, 4, and 12**).

## Lola assignment staging checks

After independent staging approval, apply the assignment migration once after the supplier and goal migrations. Deploy the web and API from the same reviewed revision. Use a dedicated Railway cron service rooted at `/backend` with the backend dependencies, the isolated snapshot sandbox settings and `LOLA_STAGING_ASSIGNMENTS=enabled`. Run `python -m tasks.staging_lola_assignments` every 15 minutes (`*/15 * * * *` UTC), restart policy Never. Keep the dashboard worker and snapshot job separate. Leave the general Beat schedule disabled in staging.

1. Confirm the service uses the allowlisted staging project, database, sandbox company and Redis instance. Keep all outbound actions disabled. Check the deployment SHA on each service.
2. Confirm a proposed investigation on Home. Verify the next run writes dated evidence, that a repeated proposal leaves one open plan, and that pause prevents further checks. Test the partial-data branch with one missing measurement alongside a known risk.
3. Use only synthetic settlement documents. A wrong, missing or conflicting claim reference must never enable assignment approval. A single matching document may be confirmed once. Verify the audit record and replay rejection. Verify a second user cannot read personal defaults.
4. Disable the dedicated cron to stop the pilot. Revert the web and API together and retain assignment history. Keep staging results separate from production approval.
