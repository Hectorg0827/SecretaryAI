# Lion BI (SecretaryAI) — Engineering Baseline & Live Handoff

**Last updated:** 2026-11-30 (Cycle 6 — Phase 1 Complete + Phase 2 Production Deploy Runbook & Least-Privilege Registrar)  
**Default Branch (`origin/HEAD`):** `claude/secretaryai-tech-spec-lqBZj` (`79fa6399ebd7c5ae254cbe6d62f0552d3bb30270`, `CI` run `46567215443` **PASS**, `CodeQL` run `46567215426` **PASS**)  
**Authoritative Launch Plan:** `docs/ACTION_PLAN_TO_LAUNCH.md` (15 GA finish-line checks: `1/15` complete — **Check 11 PASS** — and `3/15` partial)  
**Release Status:** **`NO-GO`** (Phase 1 complete; production Supabase/Railway/domain, signed desktop installers, live Stripe charge, and published legal docs remain ahead in Phases 2–5)

---

## Fixes from testing with a real QuickBooks company (2026-12-28)

Three independent pull requests against the default branch, found by using
app.lionbi.app with a test company in QuickBooks Online.

- Stock: a product at or below its QuickBooks reorder point is now "low" on
  Home, Logistics and for Lola, even with no sales rate. Screens say how many
  products could not be checked. Lola looks things up without asking first and
  answers simple questions briefly.
- Dates: Finance planning and Sales Desk use the company's time zone
  (`app/utils/company_date.py`), not the server's UTC day. Other modules still
  call `date.today()` (insights, snapshot, chat): not changed.
- Finance: `/finance` shows amounts from the finance planning reads. Currency
  comes from QuickBooks Online preferences when multicurrency is off;
  otherwise, and on QuickBooks Desktop, the user still confirms it.
- Live check after deployment (2026-12-28, app.lionbi.app): stock, dates,
  Finance and currency PASS. Lola still added unrequested risk notes to simple
  answers; her instructions now make short the default (separate change,
  compared on claude-sonnet-4-6 with made-up data). Live check: simple
  questions PASS; "What needs my attention?" FAIL, it read an old snapshot.
- Follow-up: that answer reads stock live (`leadership/health.py`), the
  overnight and 6-hour checks use reorder points, Home has "Refresh now", and
  Lola no longer suggests a bank feed. Live check: NOT RUN.
- Known gap, not changed: `tasks/inventory_alerts.py` never attaches the
  database, so sales rates read as 0 there and it cannot find "critical" items.

## Calmer web layout: short menu, All tools, light look (2026-12-28)

- `frontend/src/lib/navigation.ts` is the single list of screens. The sidebar
  (seven areas, All tools, Settings), the tabs inside an area
  (`AreaTabs.tsx`) and `/tools` (`AllTools.tsx`) all read it. No route, role
  guard or server permission changed. A new screen must be added there:
  `navigation.test.ts` compares it with the routes in `App.tsx`, and
  `backend/tests/test_feature_reachability.py` with server access.
- The signed-in app is light. Colours are tokens in `index.css`; since
  the "One definition of sales" change below, sign-in pages are light too. Lola's orb is kept, smaller, beside the greeting on Home.
- Checked with sample data in Chromium only: browser, phone-width and axe
  scripts in `ci.yml`. Firefox, WebKit and a real company's data: NOT RUN.
- Known gaps: "What Lola found", "What Lola checked" and "Your desk" are not
  translated into Spanish; a Portfolio area, clickable figures, saved reports
  and Lola for finance roles are not built.

## Steady database connections (2026-12-24)

- Production incident, 2026-12-24 16:27 UTC: nine requests got 503 at once
  (`Session check unavailable at user_lookup (WriteError)`). The Supabase
  library shares one HTTP/2 connection per process and does not notice when it
  has dropped. The same error was reproduced locally against an HTTP/2 server.
- `app/utils/steady_db.py` gives the shared client (`get_db()`) and AI cost
  tracking separate HTTP/1.1 connections and repeats a dropped *read* once.
  Writes are never repeated. Clients that single tasks and login create for
  themselves are unchanged.

## AI switchboard and cost tracking (2026-12-24)

- `app/ai/switchboard.py` is the only module that calls an AI model; a test
  enforces it. Models are unchanged.
- Backup: `app/ai/openai_backup.py` answers when Claude fails or is too slow,
  once `OPENAI_API_KEY` is set. It has only been tested against a simulated
  OpenAI. `AI_BACKUP_DRILL=true` sends everything to OpenAI for a practice run.
  Screen control has no backup.
- `app/ai/usage.py` records each call's exact cost and enforces
  `AI_MONTHLY_LIMIT_USD` (default 175 per company, UTC month; a row in
  `ai_spending_limits` overrides it). Morning briefing and weekly report are
  never blocked. If the database cannot be read, AI keeps working.
- Everyone sees a meter in the sidebar (`GET /api/settings/ai-meter`): the
  team's share used and their own. To sell more use later, raise the company's
  row in `ai_spending_limits`.
- Owners see detail at `/admin`; dollars only for `AI_COST_VISIBLE_COMPANY_IDS`.
- Migration `20261224120000_ai_usage.sql` was applied to staging and production
  on 2026-12-24 with the owner's approval, then #310 was merged. First live
  costs were recorded the same day.
- Whisper speech-to-text is not covered.

## Roles, pricing, bill backs and setup (2026-12-24)

Four independent pull requests against the default branch, in suggested order.
They were also merged together locally and passed the full backend, frontend
and schema checks as one tree.

| Branch | What it adds | Migration |
| --- | --- | --- |
| `claude/job-role-access` | Each job role reaches its own pages; `test_feature_reachability.py` fails when a new route has no screen | none |
| `claude/fob-pricing-autopilot` | `/pricing`, `/rate-changes`: landed cost from FOB, monthly rate review, two-person price approval, posting and published-price checks, QuickBooks product sync | `20261224100000_pricing_autopilot.sql` |
| `claude/supplier-bill-backs` | `/bill-backs`: supplier arrangements (credit or check), claims, settlements | `20261224110000_supplier_bill_backs.sql` |
| `claude/company-setup` | `/company-setup` and the screens missing for existing routes | none |

- Both migrations were applied to staging (`xerktvdgjvjozvckjyfp`) on
  2026-12-24 with the owner's approval and checked there. Production does not
  have them and needs its own approval, before the matching code is deployed.
- **Merging deploys production.** The production Railway services follow the
  default branch without waiting for checks. Staging does not: it still runs
  the older branch `claude/charming-pasteur-lcflqm`.
- `quickbooks_product_sync_enabled` is off. Test on a QuickBooks sandbox first.
- The production database already allows the finance and department roles
  (read-only check, 2026-12-24); the owner approved their use there.
- NOT TESTED against live systems: QuickBooks writes and deposit reads, the
  government pages read by the monthly review, and phone/email alerts.
- After `claude/company-setup` merges, remove the "Planned in the setup and
  missing-buttons change" entries from `feature_reachability_known_gaps.json`.

## 1. Current Architecture & Live Environment Provenance

### Application & Service Topology
- **Web Frontend (`frontend/`):** React + TypeScript + Vite 8 + Tailwind CSS v4 + React Router v7 (`VERSION=1.0.6`). Core v1 surfaces: Sign-up/Sign-in, Executive Dashboard, Insights YoY Sales Report (QuickBooks read-only by customer/brand/rep/product), Lola Home (approved orb + grounded chat/voice), Connectors, Settings, and Stripe Billing. Disabled modules (`Logistics`, `Compliance`) are hidden dynamically via `GET /api/settings/modules`.
- **Desktop Client (`desktop/`):** Tauri 2 (Rust + React + Vite 8) for macOS (ARM/Intel) and Windows (`VERSION=1.0.6`). Stores session credentials in OS Keychain / Windows Credential Manager (`secretary-auth/token`) and encrypts cached SQLite `data_json` payloads with AES-256-GCM.
- **Mobile Client (`mobile/`):** Expo / React Native client (`VERSION=1.0.6`, deferred to post-v1; mobile users can use the responsive web app in v1).
- **Cloud Backend (`backend/`):** Python 3.12 FastAPI (`fastapi==0.143.3`, `starlette==1.8.0`), `PyJWT==2.15.1` (HS256, fail-closed Redis JTI revocation and single-use refresh rotation), `PolicyEngine` + durable approval queue, exact-`Decimal` financial/inventory calculation services, and Anthropic Claude orchestration for Lola.
- **v1 Module & Security Switches (`backend/app/config.py`, `backend/app/middleware/module_guard.py`):**
  - `LOGISTICS_ENABLED=false` (default off in v1; owner decides when to enable). Company deletion cascade risk `#206`: **fixed in code** by migration `20261221070000` (company FK on `logistics_events` → `ON DELETE RESTRICT`, disposable-PG test `scripts/test_logistics_company_delete_restrict.sql`) plus app guard `app/company_erasure/deletion_guard.py`; **NOT applied to any hosted Supabase project**
  - `COMPLIANCE_ENABLED=false` (default off in v1; regulatory price-posting requires counsel sign-off)
  - `COMPUTER_USE_ENABLED=false` (default off in v1; multi-worker Redis session proof `#53` pending live verification)
  - `SECRETARYAI_AR_PAYMENT_PREVIEW_ENABLED=false` (owner-only staging gate)
  - `SECRETARYAI_ENFORCE_RUNTIME_DB_ROLE_AUDIT=true` in production (fail-closed `secretary_runtime` startup capability gate)
  - `SECRETARYAI_RESTRICTED_REGISTRAR_ENABLED=true` in production (routes `POST /auth/register` exclusively through `secretary_registrar` → `secretary_internal.register_owner_atomic`, refusing staging/preview project refs)
- **Background Workers:** Celery + Redis 7 (`celery_app` worker + single-instance `beat` scheduler) protected by `@locked_task` distributed locks.
- **Database & Storage:** Supabase PostgreSQL 17 with Row-Level Security (`85/85` RLS-enabled public tables on the complete **56-file** ordered production migration set), append-only stock/purchasing/logistics/execution ledgers, and private quarantine storage + ClamAV Unix-socket (`zINSTREAM`) malware attestation.

### Live Infrastructure State
- **Canonical Manifest Version:** `1.0.6` across all 6 manifests (`scripts/check_versions.sh` **PASS**).
- **Default Git Branch (`claude/secretaryai-tech-spec-lqBZj`):** Updated via Phase 1 Consolidation **PR #235** (`79fa6399ebd7c5ae254cbe6d62f0552d3bb30270`). Push `CI` (`46567215443`) and `CodeQL` (`46567215426`) are both **PASS** (**GA Check 11 COMPLETE**).
- **Staging Railway (`SecretaryAI-Staging`, `77513c77-44df-485e-a927-d57d6a80b2c1`):** Redeployed 29 Nov from `claude/charming-pasteur-lcflqm` (`033b1a0` / `7960a652`), verified with live smoke tests and live QuickBooks Online sandbox AR preview reconciliation. Can now be pointed at `claude/secretaryai-tech-spec-lqBZj` (with `LOGISTICS_ENABLED=true` / `COMPLIANCE_ENABLED=true` on staging if testing `v1.1` modules there).
- **Shared Supabase Staging (`xerktvdgjvjozvckjyfp`, `SecretaryAI-Staging`):** `ACTIVE_HEALTHY` (PostgreSQL 17.11). **`0` active preview branches (`$0.00/hour` preview compute spend).**
- **Production Infrastructure:** **Does not exist yet** (`Phase 2` of `docs/ACTION_PLAN_TO_LAUNCH.md`, guided by the rewritten `docs/DEPLOY_CHECKLIST.md`). Never promote `SecretaryAI-Staging` into production.

---

## 2. Phase 1 Completion & Remaining 9 Open PRs (Down from 111)

- **PR #235 Merged (`79fa6399ebd7c5ae254cbe6d62f0552d3bb30270`):** Unified all 1,338+ commits into `claude/secretaryai-tech-spec-lqBZj` with `24/24` PR checks green, `4,036+` backend tests passing, `0` dependency advisories, and `0` CodeQL alerts.
- **102 Open PRs Tidied (`Step 1.5`):** Closed 64 merged ancestor PRs (`#228` and `#74` auto-marked Merged by GitHub), 15 contained/superseded staging PRs, 5 superseded October Dependabot PRs (`#68, #70, #71, #73, #89`), and 18 deferred `v1.1` PRs (Lola Gmail/continuity stack `#133, #151, #153–#162, #166, #168, #172, #192, #195` + Logistics OCR draft `#150`). **Zero git branches were deleted**; all `v1.1` branches remain intact on `origin`.

### Remaining 9 Open PRs (Retained for Individual Review / Selective Porting)
| PR | Branch | Summary & Recommended Disposition |
|---|---|---|
| `#178` | `fix/staging-finance-source-date-parity-20261115` | Small finance AR/AP source-date integrity gate (+102/-2); candidate for small standalone port to default branch. |
| `#177` | `agent/staging-unread-count-evidence-20261115` | Dashboard unread-email lower-bound indicator (+116/-2); relevant if Gmail/Outlook ships in v1. |
| `#149` | `fix/lionbi-owner-acceptance-source-parity-20261114` | Account date, Lola inventory UoM, and COLA claim guard (+174/-21); candidate to port small Lola/account accuracy parts. |
| `#146` | `fix/staging-pricing-finance-role-boundary-20261114` | `FinanceRoleBoundaryMiddleware` `PRICING_BILLBACKS_ENDPOINTS` allowlist (+143/-1); review before enabling Pricing staff roles. |
| `#126` | `fix/pass5-snapshot-adapter-safe-diagnostics-20261113` | Snapshot adapter failure classification without credential exposure; candidate for small security port. |
| `#124` | `fix/pass5-cron-diagnostics-live-staging-20261113` | QBO/cron parts already on default branch (`04f6f195`, `f86b296c`); only 1-line Google refresh log scrub in `tasks/base.py` + `test_task_oauth_log_safety.py` remains to port. |
| `#108` | `claude/focused-allen-ayzjte` | Older 7.2k-line multi-topic branch against Oct-17 baseline; requires targeted diff audit before closing or cherry-picking. |
| `#105` | `ccr-b8ebf1c3-j4d8xn` | Older desktop `LolaPanel.tsx` Workstream 4 branch (+5.3k/-110); evaluate for post-v1 desktop UX. |
| `#81` | `governance/solo-founder-release-policy-20261027` | Solo-founder internal release approval policy doc (+86/-0); optional owner governance decision. |

---

## 3. Verified Technical & Security Milestones (Cycles 1–6)

| ID | Sev | Component | Resolution & Evidence | Status |
|---|---|---|---|---|
| **DB-233-1..3** | **P0** | `hosted_replay.py`, `hosted_preflight.py` | Atomic single-transaction 46-migration hosted replay (`prepare_transactional_sql()` + `pg_current_xact_id()` continuity + byte provenance) & fail-closed TLS preflight. | **VERIFIED LIVE (28 Nov)** |
| **SEC-215-1** | **P0** | Hosted Disposable Replay & Real-Auth RLS (`#211`, `#215`, `#232`) | Executed on PostgreSQL 17.12 (`ontqkqgofkghsdgtqwsm`): `0` `anon`/`authenticated` `TRUNCATE`, no `logistics_events` `DELETE`, GoTrue `custom_access_token_hook` active, `rls_authenticated_acceptance.mjs` **PASS**, `0` post-run residue, preview branch deleted (`HOSTED_EVIDENCE_20261128.md`). | **CLOSED (46-File Core)** |
| **FIN-208-1** | **P1** | QuickBooks Online Sandbox AR Reconciliation | Verified live on `SecretaryAI-Staging` including credit memos applied inside payments (`6ecc212e`, `48796aee`) and YoY Insights sales report (`8d6042b0`). | **VERIFIED IN STAGING** |
| **SEC-CODEQL-235** | **P1** | CodeQL Remediation & Lockfile Hygiene (`PR #235`) | Remediated all 16 CodeQL alerts (`pbkdf2_hmac`, linear email/supplier-ref parsers, SHA-pinned `supabase/setup-cli`, `sanitize_log_value()`); default-branch `CodeQL` run `46567215426` **PASS** (`0` alerts). | **VERIFIED ON DEFAULT BRANCH** |
| **MOD-V1-1** | **P1** | Non-v1 Module Switches (`Step 1.6`) | `LOGISTICS_ENABLED=false`, `COMPLIANCE_ENABLED=false`, `COMPUTER_USE_ENABLED=false` enforced across backend routers, Lola chat helpers, and web navigation (`GET /api/settings/modules`). | **VERIFIED ON DEFAULT BRANCH** |
| **OPS-201-P2** | **P1** | Production Deploy Guide, 56-File Schema & Registrar (`Step 2.1`) | Rewrote `docs/DEPLOY_CHECKLIST.md` as click-by-click non-developer setup; enabled `SECRETARYAI_RESTRICTED_REGISTRAR_ENABLED=true` for dedicated `production` Supabase refs; **verified the exact 56-file production schema + `secretary_runtime` + `secretary_registrar` + `custom_access_token_hook` live on hosted Supabase PostgreSQL 17.12 (`nekkxmkptxzlyzfkzbbq`, `85/85` RLS tables, `56/56` provenance rows, `0` residue; `HOSTED_56_EVIDENCE_20261201.md`)**. Disposable preview branch `phase2-56file-dryrun-20261201` deleted and verified on 2026-12-03 (`0` non-default preview branches remain). | **VERIFIED LIVE ON HOSTED PG17.12** |

---

## 4. Production Release Gate Matrix (`G0`–`G6`)

| Gate | Scope | Status | Remaining Launch Requirement (`docs/ACTION_PLAN_TO_LAUNCH.md`) |
|---|---|---|---|
| **G0 — Stability** | Single branch, green default-branch CI, prod infra | **PARTIAL** | **Check 11 PASS** (`79fa6399` green on default branch; `9` open PRs). Provision fresh production Supabase + Railway + DNS (`Phase 2`, `Check 1`). |
| **G1 — Integrations** | QuickBooks Online prod keys, SendGrid, Stripe | **BLOCKED** | QBO sandbox verified on staging; requires Intuit **production** keys, verified SendGrid sender, and pilot customer real QBO connection (`Checks 6, 7`). |
| **G2 — Workflows** | Core v1 scope (Auth, QBO, Dashboard, Insights, Briefing, Billing) | **BLOCKED** | Non-v1 modules switched **OFF** by default; prove live prod sign-up → QBO → morning briefing → paywall (`Phase 4`, `Checks 5–9`). |
| **G3 — Lola AI** | Grounded COO answers & morning briefing | **PARTIAL** | 6-category deterministic offline eval suite **PASS** (`$0.00` spend); requires pilot confirmation that live morning briefing numbers match QuickBooks (`Check 7`). |
| **G4 — Security** | RLS, least privilege, 0 dependency vulns, bugs `#53–#56` | **PARTIAL** | 46-file hosted replay + real-Auth RLS **PASS**; 56-file + `registrar_rpc` local PG17 **PASS**; `0` dependency advisories; `0` CodeQL alerts; 56-file hosted preview dry-run (`Step 2.1`) **PASS** and preview branch deleted; `#53–#56` closed 2026-12-23 with real-Redis and read-only database proofs (`Check 13`), deployed to production, not repeated there. |
| **G5 — Launch Ops** | Stripe live billing, uptime alert, backup/restore drill | **BLOCKED** | Execute production backup-restore drill (`Step 2.9`, `Check 14`) and live `/health` downtime alert test (`Step 2.8`, `Check 15`). |
| **G6 — Final Release** | Signed macOS/Windows installers, published legal docs, GO signoff | **NO-GO** | Obtain Apple Developer ID + Windows Authenticode certs, publish v1.0.7 installers (`Phase 3`, `Checks 2–4, 12`), publish lawyer-approved Terms/Privacy/LICENSE (`Phase 5`, `Check 10`). |

---

## 4b. Logistics v1.1 import / inventory workstream (2026-12-22, code only, NOT deployed)

- Migrations (backend root only, not in the 56-file production set): `20261221070000_logistics_company_delete_restrict.sql`, `20261221071000_import_inventory_traceability.sql` (append-only `inventory_lot_movements` with RESTRICT FK, `sku_supply_profiles`, `vessel_tracking_subscriptions`; RLS + tenant SELECT policies, no client grants). Both are tested only in rolled-back disposable PostgreSQL via `scripts/validate_schema.sh`.
- Ocean tracking: `logistics/vessel_tracking.py` (Terminal49 + Vizion adapters, 6-hourly Celery job `tasks.vessel_tracking.poll_all`). Off unless `LOGISTICS_ENABLED` and `VESSEL_TRACKING_ENABLED` are true and `TERMINAL49_API_KEY` / `VIZION_API_KEY` is set. Live provider acceptance: **NOT RUN** (mocked HTTP only).
- Lot traceability, inventory planning and recall API under `/api/logistics/inventory/*`; Stock Planning tab in the web Logistics page; depletion/inventory report parsing in `app/file_ingestion/supply_reports.py`; 9-stage end-to-end test `test_nine_stage_end_to_end.py`.

## 4c. Approved drafts are sent (2026-12-22; deployed, sending still off)

- Approving a customer reply (`email_reply`), supplier purchase order (`purchase_order`) or payment reminder (`draft_collection_reminder`) now freezes the exact email and queues it (`/api/actions/approve`, on by default; `SECRETARYAI_DURABLE_APPROVAL_ENABLED=0` switches it off). Celery beat `approved-email-delivery` (every 2 min, `tasks.approved_email_delivery.deliver_due`) sends it once through the company's own Gmail/Outlook after the kill switch, approver re-check and outbound watchdog; explicit refusals retry with backoff (max 5), unclear outcomes are never resent.
- Sends only where `SECRETARYAI_DEPLOYMENT_ENV=production` (or staging with the one-mailbox pilot) **and** the live-email switch (`SECRETARYAI_EMAIL_DELIVERY_MODE=live`, `SECRETARYAI_LIVE_EMAIL_DELIVERY_APPROVED=1`) **and** `SECRETARYAI_EXECUTION_DATABASE_URL` (role `secretary_executor`, LOGIN credential provisioned by an operator) are set.
- Migration `backend/supabase/migrations/20261222200000_approved_draft_email_delivery.sql` (needs V10–V15) is applied to production; the worker logs `execution database not configured` (2026-12-23) until `docs/DEPLOY_CHECKLIST.md` Part C sets the `secretary_executor` login on both `api` and `worker`. Tested in disposable PostgreSQL 16 via `scripts/validate_schema.sh` + `scripts/test_approved_draft_delivery_integration.py`. Live Gmail/Outlook send: **NOT RUN**.
- Financial consent is decided by the server at approval: if the frozen subject/body matches the watchdog's `contains_financial_data` (amounts **or** words such as invoice, past due, balance due) and goes to a non-team address, `/approve` answers 422 `financial_consent_required` and the draft stays pending; the dashboard card and email inbox ask, then retry with `financial_disclosure_approved`. Emails already frozen without consent still fail at the worker (`financial_not_approved`) and cannot be re-approved; the owner re-drafts them.
- Paused companies (`automation_controls.paused`) are left out of `list_due_outbound_emails`, and the worker looks further (bounded) past any emails it must leave waiting, so one paused company cannot block others; their emails send after resume. The migration now needs `20261221120000` applied first.

## 4d. Production unlocks and local-time briefing (2026-12-24; code only until merged)

- Password reset, team invitations and management, Outlook connection, and the finance workspace were staging-only. They now also run where `SECRETARYAI_DEPLOYMENT_ENV=production`; rules live in `app/utils/deployment.py`. Staging keeps its fixed hosts and one-mailbox rule; any other environment still gets 404.
- Account emails in production need `SECRETARYAI_INVITE_DELIVERY_ENABLED=true` on `api`; Outlook needs the three `MS_*` variables (`docs/DEPLOY_CHECKLIST.md`).
- `ActiveSessionBoundaryMiddleware` now runs in production: removing someone, changing a role or changing a password ends old sessions at once. It costs one `users` lookup per signed-in request and answers 503 if that lookup fails.
- Production refreshes store read-only invoice/bill counts for QuickBooks Online companies, which the finance workspace shows. The profit-and-loss comparison and AR payment preview stay sandbox-only.
- Morning briefing: beat runs `tasks.morning_briefing.dispatch_due_briefings` every 15 minutes and queues each company once per local weekday from 6 AM (`companies.timezone`), with catch-up until 9 AM. `morning_briefing_enabled=false` stops the email only; the dashboard snapshot and in-app briefing continue. Snapshots are not refreshed at weekends, so the finance page can report "unavailable" then.
- Live production email, Outlook consent and real QuickBooks counts: **NOT RUN**.

## 5. Immediate Next Actions (Phase 2)

1. **Merge the Phase 2 Prep PR (`phase2/production-deploy-checklist` → `claude/secretaryai-tech-spec-lqBZj`):**
   - Lands the rewritten `docs/DEPLOY_CHECKLIST.md`, production `secretary_registrar` enablement in `backend/app/config.py`, 56-file PostgreSQL 17 CI verification, and updated Phase 1 completion status.
2. **Step 2.1 Complete (Throwaway Supabase Dry-Run & Teardown):**
   - The 56-file hosted Supabase PG 17.12 dry-run passed with `85/85` RLS tables and `0` residue (`HOSTED_56_EVIDENCE_20261201.md`), and the temporary preview branch has been deleted (`0` active preview branches).
3. **Owner Setup Clicks (`Steps 0A/0B` + `Steps 2.2–2.6` in `docs/DEPLOY_CHECKLIST.md`):**
   - Finalize `0A.1–0A.4` decisions and start `Phase 0B` long-lead items (Apple Developer ID, Windows code-signing cert, Intuit Production keys, Stripe live activation, SendGrid verified sender, domain, lawyer review).
   - Follow `docs/DEPLOY_CHECKLIST.md` Parts A–D to create `SecretaryAI-Production` on Supabase Pro and Railway.

## Simpler Sales report (2026-12-28)

- `/insights/sales-report` opens with one headline, a chart against the same
  dates last year, then one table by customer, brand, rep or product. Clicking
  a row filters to it and moves to the next breakdown. The period, filters and
  grouping are in the page address. Both languages are complete.
- The API sends one more column per invoice line: `day`, counted from the start
  of its own period. The cache key moved to `v2`. What counts as a sale, who
  can open the report and the database are unchanged.
- Sales Desk still has its own smaller sales table (`/api/sales-ops/sales`).
- Real QuickBooks data, Firefox and WebKit: NOT RUN.

## One definition of sales, and light everywhere (2026-12-28)

- Sales = invoices + sales receipts - credit memos - refunds, after discounts
  and before sales tax (`app/intelligence/net_sales.py`). The dashboard and
  Lola already used it. The Sales report, company goals, the Sales Desk
  scorecards and sales table, and Lola's answers to a rep now use it too.
  `backend/tests/test_one_definition_of_sales.py` proves the Sales report equals
  the dashboard to the cent for QuickBooks Online and Desktop shaped data.
- What no product explains (invoice discounts, freight, rounding) is one row,
  "Discounts, freight and other". A credit lowers sales and quantity but is not
  an order. A credit with no rep goes to the customer's rep only when every
  sale to that customer in the period names that one rep.
- A goal for a brand counts that brand's product lines less its returns; a
  discount on a whole invoice is not split between brands.
- Deliberately unchanged: contests (own return rules, they decide payouts),
  buying-habit alerts (they look at orders), brand scorecards, and margins
  (product lines less credits, because they compare with product cost).
- The report's cache key moved to `v3`. Each report makes six more QuickBooks
  reads (receipts, credit memos and refunds, for two years).
- Sign-in, sign-up, invitation and password pages, dark buttons and the desktop
  app use the light colours. The desktop app changes only with its next release.
- "Supabase Preview" check: it compares `supabase/migrations` with the STAGING
  database. Staging holds changes recorded under other version numbers, or kept
  in `backend/supabase/migrations`, so it fails on every commit. Read only, on
  2026-12-28: production lists every change made since 2026-12-21, by name
  (`mail_center` is there as `lola_email_action_center`). Nothing was changed.
  See `STAGING_MIGRATION_RECONCILIATION.md` before repairing it.
- NOT RUN: real QuickBooks data, Firefox, WebKit, the desktop app after
  sign-in, the phone app.

## Reports visual phase 1 (2026-12-29, separate frontend-only candidate)

- Reports opens the existing dashboard first for roles already offered it, otherwise the existing report library. The sales chart moves to the top; existing health widgets and counters remain; briefing and operational detail are expandable. Existing report routes, authorization checks, source freshness messages, and API contracts are unchanged.
- Role-filtered shortcuts to existing sales, goals, and receivables reports; searchable and filterable report library; responsive stat/summary chart layouts. No financial computation changed. No schema, database, QuickBooks or deployment change.
- Local targeted UI tests: PASS (47 tests against the available frontend source subset; mocked dashboard data, not live provider access); TypeScript: PASS. Initial local build: PASS; full exact-head CI and independent live browser/permission acceptance: NOT RUN. Existing legacy endpoint permissions are not equivalent to verified individual QuickBooks grants.
- This is independent of the unmerged secure Report Studio stack (#328). Personal report definitions, individualized QuickBooks permissions, and verified YTD/quarterly goals remain outside this phase. Overall production clearance #206 remains NO-GO; no merge or production deployment performed as part of this candidate.

- Follow-up full CI (run 52637428986): FAIL (697 passed, 5 failed); four pre-existing dashboard tests needed router context for the new links and the sidebar test expected the intentional old label. Keep all source and reload assertions; update the router harness and label, add tab route assertion. Add browser smoke for actual compiled Reports navigation, search, chart, mobile/desktop overflow and restricted viewer visibility, plus axe coverage for both routes. Also fix the mobile scroll container so headers and KPI tiles can scroll with charts. Local focused tests PASS (64/64, including all five previous failures); Python browser/axe script compilation PASS. Local Chromium binary absent; browser execution BLOCKED locally, planned in hosted CI. No deployment; exact-head CI rerun required.

## Reports command center UI candidate (2026-12-28)
- Draft replaces /insights report catalog with role-filtered performance widgets, period selector, sales chart, drill-through breakdown, account and inventory snapshot tiles, finance links/confirmed AR, and a searchable report library. Per-device layout choices store widget IDs only and are scoped to tenant, user and role.
- Existing Lion BI report authorization unchanged; company-credential model does not prove individual QuickBooks entitlement. See `docs/REPORT_COMMAND_CENTER_ACCESS_GATE.md`. **NO-GO for production** until verified provider permission mapping, server-side row/field scopes, cache/export/Lola enforcement and security negatives pass. No migrations or deployments authorized in this cycle.
- Synthetic regression tests added; CI/provider acceptance and latency measurement pending.

## Goals and My reports extension (2026-12-28)
- Added calendar YTD and current-quarter goal cards (confirmed target, actual, remaining, attainment); explicit start date in existing goal form. Goals are not added together or fabricated; unavailable sales leave the actual and gap blank.
- Separate My reports page supports named sales configurations, relative/custom dates, grouping, row view, saved detail filters, preview, rename/edit/delete. Other role-approved report modules can be saved as shortcuts. No database changes; definitions are device-local only. Arbitrary datasets, configurable columns and cross-device persistence remain future work.
- Added synthetic goal and definition validation tests. Verification pending; direct provider-permission enforcement and authenticated QBO/QBD acceptance remain BLOCKED. **NO-GO** for production.

- Added CSV download for saved sales reports (fresh request, source/window and coverage validation), sanitized template links and email-client link composition; no sender permissions or report figures travel in the link. Actual file sharing/email attachment and non-sales exports are not implemented; provider-level authorization remains BLOCKED.

## Permission-scoped Report Studio candidate (2026-12-28)
- New `/api/report-studio` and `/insights/report-studio` vertical slice. QBO grant verified server-side against live active session, tenant, user, role, dataset/field/entity scope, unique realm, environment, connected-at timestamp and 24h evidence expiry; rechecked after provider reads and exports. No grant is writable by an app user. QBD and unknown grants denied. Source-scoped sales aggregates, inventory quantity and customer-name/state snapshots only; no raw facts sent. CSV/XLSX and personal definition CRUD implemented; saved definitions not results. User link sharing is template-only. Independent manual source verification/provisioning required; not automatic QuickBooks permission synchronization.
- `docs/REPORT_STUDIO_SCHEMA_REVIEW_ONLY.sql` is a review-only additive schema; do not apply to shared or production. No schema rollout, grants, or data copied. Existing legacy report APIs/dashboard/Lola remain outside this new guard; **NO-GO** for merge/deploy until central coverage, migration review and provider acceptance. Advanced goal dimensions, finance/AP/AR/other datasets, PDF, schedules, actual file delivery and Lola report integration remain pending.
- Previous sharing/download web CI PASS; new focused synthetic tests added; new CI and live QBO/QBD acceptance NOT RUN.

## Verified overview, PDF, and isolated report containment (2026-12-28)
- Prior full backend CI FAIL: only route reachability scanner and paywall classification failed; web + responsive acceptance PASS. Corrected actual frontend route template literals and paywall manifest (no test exemptions).
- New `GET /api/report-studio/overview` uses one YTD and prior-year source query (multiple provider reads within that adapter call). Applies grant scope before MTD/QTD/YTD and chart aggregations, only emits allowed prior sales/orders. Company-wide goals require company scope, explicit `goal_target` grant field and unique confirmed exact date/currency target; missing/ambiguous/unauthorized targets never guessed.
- New `/insights/secure-overview` candidate with core KPI, goals and trend widgets; layout is device-local and the old command center is not removed until secure migration. PDF export uses local escaped HTML, no JS/network and fresh grant check, limited to 1,000 rows. No actual file attachments sent.
- Opt-in `SECRETARYAI_REPORT_ONLY_ACCEPTANCE_ENABLED` restricts API paths to exact report-studio/essential endpoints on isolated staging sandbox only; settings reject shared/known forbidden refs and production deployment. It is a containment test mode, not a replacement for normal app authorization. Not activated. Real legacy direct-report, finance, dashboard, other department and Lola routes in normal mode remain outside the new grant; release remains **NO-GO**. No source grants provisioned, no migrations applied, no deployment.
- New tests for scoped period arithmetic, target ambiguity, denied source acquisition, PDF HTML escaping and route isolation; local/CI status pending.

- Local synthetic Python syntax, scoped overview totals, goal ambiguity/visibility, PDF HTML escaping and containment middleware HTTP checks PASS. Local PDF render BLOCKED: installed Chromium wrapper points to missing executable, so added real non-root offline PDF smoke to the existing backend container CI job. Full new CI pending.


## Open invoice and supplier bill aging (2026-12-28)
- PR #328: adds individually granted receivables and payables Report Studio datasets with exact customer/vendor scopes and current positive-balance aging. Shared deterministic minor-unit arithmetic; unaged amounts for absent due dates. UI, scoped templates, preview, and exports preserve grant boundaries; no accounting writes. Open balances are not ledger-reconciled AR/AP, exclude unapplied credits and other ledger entries, and are not historical snapshots.
- Dedicated read-only QBO bill summary validates IDs, currency and dates and bounds source coverage; existing finance endpoints unchanged. New vendor scope requires approved grant schema and independent evidence. No grants or migrations applied; provider integration and normal-mode legacy authorization acceptance still **BLOCKED**.
- All 13 CI jobs at e20c12f PASS, including offline Chromium PDF. Receivables commit 269152bf web/build/browser and PDF smoke PASS; latest backend/native check status pending at cycle start. AP tests added; current CI pending. No merge/deploy authorization; **NO-GO** remains.


## Estimated profitability Report Studio (2026-12-28)
- Separate QBO profitability grant requires explicit current-cost/UoM attestation, verified single currency, field and customer scope. Bounded GET-only four document types and item catalog. Strict Decimal product-line sales minus current PurchaseCost times observed quantity; credit quantities reverse estimated cost, not a verified inventory movement. Missing cost or quantity yields null group estimate; no negative-sales margin. Document adjustments excluded, not net sales/GL COGS. Product/customer/brand/rep groups, charts and clearly labeled exports. No raw facts sent; same post-read and export permissions checks.
- New fixture tests for scope, return arithmetic, missing costs, invalid source, grant dependencies and export basis. Live QBO acceptance NOT RUN. Schema review-only, no grant provisioning, migrations or deployments. Actual historical COGS, target margin and normal app permission migration still BLOCKED; release **NO-GO**.


## Inventory intelligence candidate (2026-12-28)
- Separate item-scoped inventory movement and finance+inventory valuation grants. Current active QBO inventory, gross positive invoice/receipt quantities over 30 completed UTC days, estimated cover and reorder threshold status. Not physical shipment/movement, turnover, dead stock or auto-PO. Movement proof requires comparable native quantity units and permitted all-customer billed quantities for each allowed item.
- Current purchase cost x nonnegative stock estimate, separately permitted, grouped by item/brand hint/preferred supplier; unknown or negative-stock values suppress affected group. Not historical or ledger inventory valuation. No cross-item quantity summation. Source read bounded; session/grant rechecks on preview/export. Tests added, live provider acceptance NOT RUN.
- Schema review-only, no DB/grant changes, no deploy. Profitability/AP CI not visible through connector at latest check. Legacy access paths, independent grant provisioning, staging and production gates remain **NO-GO**.


## Isolated normal-app tenant reporting cutover candidate
- PR #328 now supports explicit server-configured pilot tenant UUIDs in isolated staging QBO sandbox only. Signed web user sessions in pilot deny all unmigrated API and non-bootstrap auth paths, including owner/manager, legacy finance and Lola. Exact verified reports, profile/security and emergency pause allowed. Nonpilot tenants retain standard routing. Pilot UI shows verified overview/Report Studio only, not legacy panels; old clients still face server gate.
- Config default empty; invalid IDs, non-isolated/production deployment, and outbound email/push/invite delivery rejected. No config enabled, no deployment or DB changes. Tests on exact-path/role/tenant separation added. Worker/autonomous delivery, direct storage/DB access, and connector/machine pathways still need separate migration and proof. Provider source grants and normal production application migration have not been verified. **NO-GO**.

## 2026-12-29 • PR #328 reporting acceptance

- Local signed-session HTTP tests reproduced a customer ID collision after display cleanup. Restrict the six invoice, receipt and credit inputs by exact source ID before facts, representative attribution and totals. Keep the downstream scope check. Preserve receipt, credit memo and refund currency for the report currency check. Synthetic USD reports rejected CAD in either period.
- Saved definitions now reuse grant lookups within one request and revalidate before delivery. Shared templates unavailable to the recipient no longer fall back to an unrelated report. Changing links discards in-flight previews and downloads. A session change removes the editor and saved names.
- Local evidence includes 12 unittest HTTP tests with FastAPI TestClient, signed test sessions, synthetic QBO inputs and in-memory database and revocation fixtures. Tests cover role and tenant boundaries, legacy HTTP denials including Lola, YTD and quarter targets and remaining amounts, saved views, CSV and XLSX contents, PDF HTML and revocation with a stand-in renderer. QBO money-document normalization ran with fixture query responses. Password login, production middleware stack, live Redis, live database, OAuth, live provider and real PDF browser rendering were outside this run.
- 14 focused React tests passed with Vitest 4.1.12 and happy-dom. Focused TypeScript and ESLint checks passed. Tests exercise recipient links, mailto and clipboard contents, session change, navigation and late preview and download cancellation. No email was sent. Full CI and browser acceptance remain open.
- **NO-GO for production.** No migration, deployment, grants or environment changes. The isolated Railway UAT project had no deployments. Shared Supabase staging reported failed migrations. Verify in an isolated QBO sandbox with independently confirmed users and scopes, test real revocation and PDF delivery, and close the worker, direct-access and legacy route gaps. Manual time-limited grants do not automatically track provider permission changes.

## 2026-12-29 • Verified dashboard drill-down and open report checks

- The verified overview builds definition-only links from the backend reporting date and an authorized sales dimension. Sales, prior-year sales, orders, actuals and month bars open the corresponding period in Report Studio for a fresh, user-initiated run. Summary-only access has no detail links. Widget visibility and order are stored by identity. No financial records are persisted by the layout controls.
- Active overview and preview results now use a server-side comparison of the current session and verified Lion BI grant. The UI checks about every 30 seconds and clears results on mismatch, failed verification or a missed deadline (40 seconds maximum before renewal, shorter near expiry). A revision is an opaque comparison value only. It cannot authorize requests. Live session and grant checks on all data paths remain independent. Browser timers can be suspended, and previously downloaded files cannot be recalled.
- PASS locally for 14 signed HTTP tests, 24 focused React tests, scoped TypeScript and ESLint. The February 2024 click-through exercised both screens with a mocked API. HTTP tests used in-memory persistence and synthetic provider data. Full application build and real browser PDF delivery NOT RUN. GitHub CI status unconfirmed.
- BLOCKED for live sandbox acceptance. Railway isolated UAT has no deployments. Shared staging reports MIGRATIONS_FAILED. The access checks observe Lion BI grants, not automatic Intuit user permission changes. No DB, hosting, billing, or production changes. NO-GO until source permissions, isolated acceptance, worker and other release gates are verified.

## 2026-12-29 • Production integration of reporting candidate

- Resolved the branch conflict with production 0bd85889. The unified QuickBooks adapter retains the live home currency reader and the candidate open bill summary reader. The isolated reporting sandbox now also rejects the known production database reference when configured under a staging label.
- PASS for the Vite production web bundle, TypeScript on the application import graph, 44 tests in the five frontend reporting suites and 15 backend reporting HTTP/configuration tests. Local cached tooling, synthetic sessions, in-memory fixtures and fixture QuickBooks responses were used. Full repository CI, packaged static asset verification, browser PDF and live QuickBooks user acceptance were NOT RUN.
- Read-only checks confirmed the live web domain and production service revision. Neither production nor shared staging has report_source_grants or personal_report_definitions. The shared branch reports MIGRATIONS_FAILED. Isolated Railway UAT has no deployment. The normal command center still uses legacy company-level sources. The existing isolated report-only mode must remain restricted to testing.
- Production activation BLOCKED. NO-GO until a reviewed migration and grants are verified, role and entity access is proven in an isolated QuickBooks sandbox and the standard reporting path respects the same bounds. No shared database writes, live rollout or settings changes.

## 2026-12-29 • Production Reports entry candidate

- The server now selects verified_reports for the production web shell. Reports opens the verified overview for users with financial access and Report Studio otherwise. Old report bookmarks open the current scoped catalog. Missing access or an old server response cannot select the legacy command center by default. The production middleware refuses the old sales-report and receivables reads, including trailing slashes. Account settings and pricing routes are unaffected. The isolated staging switch stays separate.
- PASS locally for 50 reporting UI tests, 16 HTTP/configuration tests, TypeScript, focused lint and the Vite production bundle. GitHub's non-root container PDF test passed on ff0e741b. Full pytest on ff0e741b exposed a missing-company profile error (one failure among 5,995 executed tests). The fix preserves the profile-only response for that case. Recheck CI on the updated commit. These are synthetic or build checks. No live customer was used.
- Production release remains BLOCKED. Do not deploy before both tables are migrated and access is verified. Missing grants withhold reports. Current coverage does not establish permission parity on other dashboard, goal, worker, AI or connector surfaces. Live UAT, actual recipient tests and a separate operational rollback check are still required. Keep the live revision in service.
- Added a PostgreSQL 17 CI-only transaction for the proposed Report Studio schema. The test checks browser privilege denial, service-role restrictions and same-user, peer and mismatched-company RLS behavior before rollback. Results belong to the CI schema job for the current head. It is not a hosted migration or production acceptance.


## 2026-12-29 • Phase 2 synchronization after visual release
- Phase 1 #339 merged at 191734943a66b6fca4444b4d809162c39d1184f3; Railway web deployment SUCCESS under explicitly approved one-time visual-only exception. All five services healthy. That exception does not apply to this candidate.
- Synchronize against current production; keep the live searchable, scrollable Report Library for standard sessions and keep verified report mode fail-closed with the scoped overview and Report Studio. Preserve the latest QuickBooks connector functionality.
- No shared database, production, billing or provider changes; exact-head CI and isolated authenticated provider acceptance are required. This remains a draft, NO-GO.
