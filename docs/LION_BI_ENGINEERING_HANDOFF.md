# Lion BI (SecretaryAI) — Engineering Baseline & Live Handoff

**Last updated:** 2026-11-30 (Cycle 6 — Phase 1 Complete + Phase 2 Production Deploy Runbook & Least-Privilege Registrar)  
**Default Branch (`origin/HEAD`):** `claude/secretaryai-tech-spec-lqBZj` (`79fa6399ebd7c5ae254cbe6d62f0552d3bb30270`, `CI` run `46567215443` **PASS**, `CodeQL` run `46567215426` **PASS**)  
**Authoritative Launch Plan:** `docs/ACTION_PLAN_TO_LAUNCH.md` (15 GA finish-line checks: `1/15` complete — **Check 11 PASS** — and `3/15` partial)  
**Release Status:** **`NO-GO`** (Phase 1 complete; production Supabase/Railway/domain, signed desktop installers, live Stripe charge, and published legal docs remain ahead in Phases 2–5)

---

## 1. Current Architecture & Live Environment Provenance

### Application & Service Topology
- **Web Frontend (`frontend/`):** React + TypeScript + Vite 8 + Tailwind CSS v4 + React Router v7 (`VERSION=1.0.6`). Core v1 surfaces: Sign-up/Sign-in, Executive Dashboard, Insights YoY Sales Report (QuickBooks read-only by customer/brand/rep/product), Lola Home (approved orb + grounded chat/voice), Connectors, Settings, and Stripe Billing. Disabled modules (`Logistics`, `Compliance`) are hidden dynamically via `GET /api/settings/modules`.
- **Desktop Client (`desktop/`):** Tauri 2 (Rust + React + Vite 8) for macOS (ARM/Intel) and Windows (`VERSION=1.0.6`). Stores session credentials in OS Keychain / Windows Credential Manager (`secretary-auth/token`) and encrypts cached SQLite `data_json` payloads with AES-256-GCM.
- **Mobile Client (`mobile/`):** Expo / React Native client (`VERSION=1.0.6`, deferred to post-v1; mobile users can use the responsive web app in v1).
- **Cloud Backend (`backend/`):** Python 3.12 FastAPI (`fastapi==0.143.3`, `starlette==1.8.0`), `PyJWT==2.15.1` (HS256, fail-closed Redis JTI revocation and single-use refresh rotation), `PolicyEngine` + durable approval queue, exact-`Decimal` financial/inventory calculation services, and Anthropic Claude orchestration for Lola.
- **v1 Module & Security Switches (`backend/app/config.py`, `backend/app/middleware/module_guard.py`):**
  - `LOGISTICS_ENABLED=false` (default off in v1; company deletion cascade risk `#206` remains open)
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
| **G4 — Security** | RLS, least privilege, 0 dependency vulns, open bugs `#53–#56` | **PARTIAL** | 46-file hosted replay + real-Auth RLS **PASS**; 56-file + `registrar_rpc` local PG17 **PASS**; `0` dependency advisories; `0` CodeQL alerts; 56-file hosted preview dry-run (`Step 2.1`) **PASS** and preview branch deleted; prove `#54–#56` on live prod (`Step 4.6`, `Check 13`). |
| **G5 — Launch Ops** | Stripe live billing, uptime alert, backup/restore drill | **BLOCKED** | Execute production backup-restore drill (`Step 2.9`, `Check 14`) and live `/health` downtime alert test (`Step 2.8`, `Check 15`). |
| **G6 — Final Release** | Signed macOS/Windows installers, published legal docs, GO signoff | **NO-GO** | Obtain Apple Developer ID + Windows Authenticode certs, publish v1.0.7 installers (`Phase 3`, `Checks 2–4, 12`), publish lawyer-approved Terms/Privacy/LICENSE (`Phase 5`, `Check 10`). |

---

## 5. Immediate Next Actions (Phase 2)

1. **Merge the Phase 2 Prep PR (`phase2/production-deploy-checklist` → `claude/secretaryai-tech-spec-lqBZj`):**
   - Lands the rewritten `docs/DEPLOY_CHECKLIST.md`, production `secretary_registrar` enablement in `backend/app/config.py`, 56-file PostgreSQL 17 CI verification, and updated Phase 1 completion status.
2. **Step 2.1 Complete (Throwaway Supabase Dry-Run & Teardown):**
   - The 56-file hosted Supabase PG 17.12 dry-run passed with `85/85` RLS tables and `0` residue (`HOSTED_56_EVIDENCE_20261201.md`), and the temporary preview branch has been deleted (`0` active preview branches).
3. **Owner Setup Clicks (`Steps 0A/0B` + `Steps 2.2–2.6` in `docs/DEPLOY_CHECKLIST.md`):**
   - Finalize `0A.1–0A.4` decisions and start `Phase 0B` long-lead items (Apple Developer ID, Windows code-signing cert, Intuit Production keys, Stripe live activation, SendGrid verified sender, domain, lawyer review).
   - Follow `docs/DEPLOY_CHECKLIST.md` Parts A–D to create `SecretaryAI-Production` on Supabase Pro and Railway.


## 2026-12-16 · Lola private watches · PR #256

**NO-GO for release.** This addendum describes an isolated candidate. Shared staging, the default branch, provider state and production remain unchanged.

- **PASS** for local watch replays and frontend tests with synthetic inputs. [Browser CI](https://github.com/Hectorg0827/SecretaryAI/actions/runs/49936975020) exercised the compiled web app against FastAPI and the scheduled decision logic at 390 and 1280 pixels with a test store. The disposable PostgreSQL checks passed on the same run. Check [the latest PR runs](https://github.com/Hectorg0827/SecretaryAI/pull/256/checks) for the final revision.
- **PASS** for frontend and desktop dependency audits after aligning the Vite patch and pinned checksums. The initial paid-router classification gap was corrected and the guard tested.
- **BLOCKED** for live public-source verification from the development workspace. Index requests failed to connect. Hosted database changes and deployment await independent review and environment-specific approval. Track #120, #206, #211 and #215.
- **PASS** for a local PostgreSQL 17.5 replay on an embedded engine with synthetic records, the PostgREST Python client and a local SQL test adapter. Two browser sizes completed the workflow. One of eight competing revisions succeeded. Database roles denied direct browser writes and reads. Hosted PostgREST remains unverified.
- **BLOCKED** for hosted scheduling. The staging project has a dashboard-only worker, an hourly snapshot cron and no separate watch service. Its database lists only the shared parent. Use the new single-company cron in an approved isolated environment. The normal Beat schedule must stay off.
- **NOT RUN** for live provider ranking, hosted cross-user acceptance and native device dictation. Outbound delivery and production rollout remain off. See the [pilot steps, checks and stop procedure](LOLA_PRIVATE_WATCHES.md).

### 2026-12-17 · Private pilot activation check

- **PASS** for offline regression tests, database-level project and owner enforcement, denied browser and server table grants, and scoped removal receipts. The temporary PostgreSQL replay used the PostgREST client with a local transport. Both browser sizes passed, along with the eight-way revision conflict test. Recheck the [current review and CI](https://github.com/Hectorg0827/SecretaryAI/pull/256/checks) before activation.
- **PASS** for a [hosted diagnostic](https://github.com/Hectorg0827/SecretaryAI/actions/runs/50053115417) retrieving NY guidance and industry listings. **FAIL** for both NJ indexes and FL notices on that runner (HTTP 403). Follow-up checks for two fixed NJ references and the FL distributor rule table preserve separate coverage. Pilot network verification remains **NOT RUN**.
- **BLOCKED** for activation. The existing shared staging and production databases are outside the pilot. The second additive migration now requires a separate database allowlist entry before use. The restricted cron and live reader require verification in that deployment. Production rollout remains **NO-GO**.
