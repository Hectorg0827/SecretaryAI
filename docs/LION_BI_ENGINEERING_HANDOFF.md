# Lion BI (SecretaryAI) — Engineering Baseline & Live Handoff

**Last updated:** 2026-11-30 (Cycle 5 — Launch Action Plan Phase 1 Consolidation, v1 Module Switches & 111-PR Audit)  
**Active consolidation branch:** `claude/elegant-keller-br7hif` → **PR #235** targeting default branch `claude/secretaryai-tech-spec-lqBZj` (`79b05284`)  
**Authoritative Launch Plan:** `docs/ACTION_PLAN_TO_LAUNCH.md` (15 GA finish-line checks: `0/15` complete in production, `3/15` partial)  
**Release Status:** **`NO-GO`** (No production infrastructure, domain, signed desktop installers, live Stripe charge, or published legal terms exist yet)

---

## 1. Current Architecture & Live Environment Provenance (Verified 30 Nov 2026)

### Application & Service Topology
- **Web Frontend (`frontend/`):** React + TypeScript + Vite 8 + Tailwind CSS v4 + React Router v7 (`VERSION=1.0.6`). Core v1 surfaces: Sign-up/Sign-in, Executive Dashboard, Insights YoY Sales Report (QuickBooks read-only by customer/brand/rep/product), Lola Home (approved orb + grounded chat/voice), Connectors, Settings, and Stripe Billing.
- **Desktop Client (`desktop/`):** Tauri 2 (Rust + React + Vite 8) for macOS (ARM/Intel) and Windows (`VERSION=1.0.6`). Stores session credentials in OS Keychain / Windows Credential Manager (`secretary-auth/token`) and encrypts cached SQLite `data_json` payloads with AES-256-GCM.
- **Mobile Client (`mobile/`):** Expo / React Native client (`VERSION=1.0.6`, deferred to post-v1; mobile users can use the responsive web app in v1).
- **Cloud Backend (`backend/`):** Python 3.11 FastAPI (`fastapi==0.143.3`, `starlette==1.8.0`), `PyJWT==2.15.1` (HS256, fail-closed Redis JTI revocation and single-use refresh rotation), `PolicyEngine` + durable approval queue, exact-`Decimal` financial/inventory calculation services, and Anthropic Claude orchestration for Lola.
- **v1 Module Switches (`backend/app/config.py`, `backend/app/middleware/module_guard.py`):**
  - `LOGISTICS_ENABLED=false` (default off in v1; company deletion cascade risk `#206` remains open)
  - `COMPLIANCE_ENABLED=false` (default off in v1; regulatory price-posting requires counsel sign-off)
  - `COMPUTER_USE_ENABLED=false` (default off in v1; multi-worker Redis session proof `#53` pending live verification)
  - `SECRETARYAI_AR_PAYMENT_PREVIEW_ENABLED=false` (owner-only staging gate)
  - `SECRETARYAI_ENFORCE_RUNTIME_DB_ROLE_AUDIT=false` (opt-in fail-closed `secretary_runtime` startup capability gate)
- **Background Workers:** Celery + Redis 7 (`celery_app` worker + single-instance `beat` scheduler / Railway read-only snapshot cron) protected by `@locked_task` distributed locks.
- **Database & Storage:** Supabase PostgreSQL 17 with Row-Level Security (`ENABLE ROW LEVEL SECURITY` across all `78` canonical public tables; `84/84` on the 54-migration parity clone), append-only stock/purchasing/logistics/execution ledgers, and private quarantine storage + ClamAV Unix-socket (`zINSTREAM`) malware attestation.

### Live Infrastructure State
- **Canonical Manifest Version:** `1.0.6` across all 6 manifests (`scripts/check_versions.sh` PASS).
- **Default Git Branch (`origin/HEAD`):** `claude/secretaryai-tech-spec-lqBZj` (`79b05284`, 1,329+ commits behind `claude/elegant-keller-br7hif` prior to Phase 1 merge).
- **Staging Railway (`SecretaryAI-Staging`, `77513c77-44df-485e-a927-d57d6a80b2c1`):** Redeployed 29 Nov from `claude/charming-pasteur-lcflqm` (`033b1a0` / `7960a652`), verified with live smoke tests and live QuickBooks Online sandbox AR preview reconciliation (including credit memos applied inside payments).
- **Shared Supabase Staging (`xerktvdgjvjozvckjyfp`, `SecretaryAI-Staging`):** `ACTIVE_HEALTHY` (PostgreSQL 17.11). **All 4 historical preview branches (`djfcginvavwuyfxxlyjv`, `toujmmvlgktprabjbccq`, `keopiqwmcrftydjvztev`, `ontqkqgofkghsdgtqwsm`) have been deleted** — `0` active preview branches (`$0.00/hour` preview compute spend).
- **Production Infrastructure:** **Does not exist yet** (`Phase 2` of `docs/ACTION_PLAN_TO_LAUNCH.md`). Do **not** promote `SecretaryAI-Staging` into production (`SEC-206-1` privileged `service_role` login + hand-patched migration history).

---

## 2. Branch Consolidation & Complete 111 Open PR Audit (Phase 1)

All active engineering lineages (`rc/lionbi-unified-foundation-20261127`, `claude/staging-qbo-ar-preview-20261128`, `claude/charming-pasteur-lcflqm`, `#208`, `#217`, `#228–#234`, `#197–#210`, `#152`) are now unified on **`claude/elegant-keller-br7hif`** (fast-forward descendant of `79b05284`).

### Verified Classification of All 111 Prior Open PRs
1. **64 Open PRs Already Fully Merged Into `claude/elegant-keller-br7hif` (Close After Step 1.4 Default-Branch Merge):**
   - `#234, #233, #232, #231, #230, #229, #228, #227, #226, #225, #224, #223, #222, #221, #219, #218, #217, #210, #209, #208, #205, #204, #203, #202, #201, #200, #199, #198, #197, #196, #194, #193, #191, #189, #188, #187, #186, #185, #184, #183, #182, #181, #180, #179, #173, #171, #170, #169, #167, #165, #164, #163, #152, #143, #142, #141, #140, #138, #134, #131, #130, #128, #86, #74`.
2. **5 Old October Dependabot PRs (`#68, #70, #71, #73, #89`) — Superseded:**
   - Replaced by the newer zero-advisory lockfile upgrades (`fastapi==0.143.3`, `PyJWT==2.15.1`, `bcrypt==5.0.0`, Vite 8, Tailwind v4, `typescript-eslint` 8.74.0). `CI / Dependency audit` runs fail-closed with `0` advisories across backend, web, and desktop. Safe to close after Step 1.4.
3. **16 Lola Chief-of-Staff Gmail / Graph / WhatsApp Continuity PRs — Deferred to Post-Launch v1.1:**
   - `#151, #153, #154, #155, #156, #157, #158, #159, #160, #161, #162, #166, #168, #172, #192, #195`. Hold/close for `v1.1` per `docs/ACTION_PLAN_TO_LAUNCH.md`.
4. **26 Historical / Cherry-Picked Staging Drafts — re-checked 2026-11-30, NOT all superseded:**
   - **10 effectively contained** (≥95% of their added lines already present in `claude/elegant-keller-br7hif`): `#103, #113, #121, #123, #125, #127, #132, #139, #148, #207`. Safe to close with a link to the merge after Step 1.4.
   - **16 need a per-PR review before closing.** Most of the lines they add, and most of the functions/tests they introduce, do not exist anywhere in the newest code. A different re-implementation is possible but unproven. Measured by added-line presence:
     - **0%:** `#212, #216, #150, #147, #146, #145, #81`
     - **0–10%:** `#105, #133, #177, #108, #149, #178`
     - **34%:** `#220`
     - **53%:** `#126`
     - **62%:** `#124`
   - Small security or accuracy fixes in this group: `#150` (log sanitising / OCR bound), `#126` (provider errors never logged), `#177` (unread count shown as lower bound), `#178` (finance source-date integrity), `#149` (Lola compliance-claim guard, inventory UoM), `#146`/`#147` (Pricing & Billbacks role access). Port these as small separate PRs to the default branch after Step 1.4. `#108` (7.2k lines, "launch-readiness fixes" incl. cross-company access) needs a security read before any decision.
   - `#81` is an optional governance document.

---

## 3. Verified Technical & Security Milestones (Cycles 1–5)

| ID | Sev | Component | Resolution & Evidence | Status |
|---|---|---|---|---|
| **DB-233-1..3** | **P0** | `hosted_replay.py`, `hosted_preflight.py` | Atomic single-transaction 46-migration hosted replay (`prepare_transactional_sql()` + `pg_current_xact_id()` continuity + byte provenance) & fail-closed TLS preflight. | **VERIFIED LIVE (28 Nov)** |
| **SEC-215-1** | **P0** | Hosted Disposable Replay & Real-Auth RLS (`#211`, `#215`, `#232`) | Executed on PostgreSQL 17.12 (`ontqkqgofkghsdgtqwsm`): `0` `anon`/`authenticated` `TRUNCATE`, no `logistics_events` `DELETE`, GoTrue `custom_access_token_hook` active, `rls_authenticated_acceptance.mjs` **PASS**, `0` post-run residue, preview branch deleted. Evidence: `docs/ops/finance_canonical_replay_20261119/HOSTED_EVIDENCE_20261128.md`. | **CLOSED (46-File Core)** |
| **FIN-208-1** | **P1** | QuickBooks Online Sandbox AR Reconciliation | Verified live on `SecretaryAI-Staging` including credit memos applied inside payments (`6ecc212e`, `48796aee`) and YoY Insights sales report (`8d6042b0`). | **VERIFIED IN STAGING** |
| **DB-234-1** | **P1** | `config.py`, `main.py`, `runtime_role_audit.py` | Fixed staging `secretary_runtime.<ref>` pooler validation and wired opt-in fail-closed `SECRETARYAI_ENFORCE_RUNTIME_DB_ROLE_AUDIT` into FastAPI startup. | **VERIFIED IN CI** |
| **AI-234-1 / SEC-234-1** | **P2** | Lola Eval, Briefing Dedup, Error Leaks (`#57`) | Exact-`Decimal` money formatting, AR collections prioritization (`collections.py`), 6-category `$0.00` offline Lola COO eval suite (incl. morning-briefing proactive alert dedup), bilingual `/transcribe`, and `admin.py`/`agent.py` raw-exception scrubbing (`4,030+` pytest passing). | **VERIFIED IN CI** |
| **MIG-152-1** | **P1** | Cross-Root Migration Version Collision | Renumbered `#152` trigger search-path lock off `20261115030000` to `20261115030500_lock_trigger_function_search_path.sql` and added cross-root guard in `scripts/test_check_migration_source_parity.py`. | **VERIFIED IN CI** |
| **MOD-V1-1** | **P1** | Non-v1 Module Switches (Action Plan `1.6`) | Added `LOGISTICS_ENABLED=false`, `COMPLIANCE_ENABLED=false`, and switched `COMPUTER_USE_ENABLED=false` by default in `config.py`, enforced across `/api/logistics`, `/api/compliance`, `/api/computer-use`, and Lola chat helpers (`test_v1_module_switches.py`). | **VERIFIED IN PR #235 (`4,032` pytest)** |
| **CI-LOCK-235** | **P2** | `desktop-lockfile-candidate.yml`, `frontend-lockfile-candidate.yml` | Merging Stack 2 (`#228–#232`) preserved Vite 8 / Tailwind v4 `1.0.6` manifests while leaving Stack 2's pre-Vite-8 SHA-256 checksums in both candidate workflows. Updated to the exact `1.0.6` zero-advisory SHA-256s (`Step 1.2`). | **FIXED IN PR #235** |
| **SEC-CODEQL-235** | **P1** | `account_security.py`, `vendor_tracker.py`, `log_safety.py`, `finance-canonical-local-replay.yml`, API loggers | Diffing all 953 files on PR `#235` against the Oct-17 default branch surfaced 16 latent CodeQL alerts across intermediate commits (`3` High: SHA-256 KDF warning + `2` polynomial regexes; `13` Medium: unpinned `supabase/setup-cli` tag + `12` CR/LF log-injection sinks). Remediated via 100k-iteration `pbkdf2_hmac`, linear-time email/supplier-ref parsers, SHA-pinned Action (`1dedf2c6…`), and `sanitize_log_value()` (`test_codeql_remediation.py`). | **FIXED IN PR #235** |
| **MIG-LEG-11** | **P1** | 11 Oct-24 Legacy Migration Modifications (Step `1.3`) | Comparing `claude/elegant-keller-br7hif` against `79b05284` shows `M` on 11 early-2025 SQL files (`6` in `backend/supabase/migrations/202503*`, `5` in `supabase/migrations/202503*`) edited on 24 Oct to tighten RLS/grants. Blocked intentionally by `check_lionbi_change_hygiene.py` pending explicit Owner Decision `0A.5` (`Step 1.3`) to add a SHA-256 fingerprint-pinned allowlist for those exact 11 files. | **AWAITING OWNER `0A.5`** |
| **SEC-206-1** | **P0** | Production Least-Privilege DB Login | Shared staging still uses privileged `service_role`/`postgres`. Fresh production (`Phase 2`) must boot from day one with `secretary_runtime` (`SECRETARYAI_ENFORCE_RUNTIME_DB_ROLE_AUDIT=true`) and `secretary_registrar`. | **PHASE 2 REQUIREMENT** |

---

## 4. Production Release Gate Matrix (`G0`–`G6`)

| Gate | Scope | Status | Remaining Launch Requirement (`docs/ACTION_PLAN_TO_LAUNCH.md`) |
|---|---|---|---|
| **G0 — Stability** | Single branch, green default-branch CI, prod infra | **BLOCKED** | Approve Step `1.3` (`0A.5`), merge Phase 1 PR into default branch (`Check 11`), provision fresh production Supabase + Railway + DNS (`Phase 2`, `Check 1`). |
| **G1 — Integrations** | QuickBooks Online prod keys, SendGrid, Stripe | **BLOCKED** | QBO sandbox verified on staging; requires Intuit **production** keys, verified SendGrid sender, and pilot customer real QBO connection (`Checks 6, 7`). |
| **G2 — Workflows** | Core v1 scope (Auth, QBO, Dashboard, Insights, Briefing, Billing) | **BLOCKED** | Non-v1 modules (`Logistics`, `Compliance`, `Computer-Use`) switched **OFF** by default; prove live prod sign-up → QBO → morning briefing → paywall (`Phase 4`, `Checks 5–9`). |
| **G3 — Lola AI** | Grounded COO answers & morning briefing | **PARTIAL** | 6-category deterministic offline eval suite PASS (`$0.00` spend); requires pilot confirmation that live morning briefing numbers match QuickBooks (`Check 7`). |
| **G4 — Security** | RLS, least privilege, 0 dependency vulns, open bugs `#53–#56` | **PARTIAL** | 46-file hosted replay + real-Auth RLS **PASS**; `0` dependency advisories; `Computer-Use` off by default (`#53`); prove `#54–#56` on live prod (`Step 4.6`, `Check 13`) + enforce `secretary_runtime` in prod (`Step 2.1/2.3`). |
| **G5 — Launch Ops** | Stripe live billing, uptime alert, backup/restore drill | **BLOCKED** | Execute production backup-restore drill (`Step 2.9`, `Check 14`) and live `/health` downtime alert test (`Step 2.8`, `Check 15`). |
| **G6 — Final Release** | Signed macOS/Windows installers, published legal docs, GO signoff | **NO-GO** | Obtain Apple Developer ID + Windows Authenticode certs, publish v1.0.7 installers (`Phase 3`, `Checks 2–4, 12`), publish lawyer-approved Terms/Privacy/LICENSE (`Phase 5`, `Check 10`). |

---

## 5. Immediate Next Actions (Owner + Engineering)

1. **Owner Decisions (`Phase 0A` & `0B`):**
   - Confirm **`0A.5` (`Step 1.3`)** if you want the SHA-256 fingerprint-pinned exception added for the 11 October-24 legacy migration files (`20250322000000_draft_expiry.sql`, `20250325000000_report_snapshots.sql`, `20250325000001_memory.sql`, `20250325000002_feed_events.sql`, `20250325000003_workflows.sql` in `supabase/migrations/`, and `20250325000001_billing.sql`, `20250325000003_compliance.sql`, `20250327000005_procurement_cycles.sql`, `20250328000007_phase1_schema.sql`, `20250331000009_phase6_ingestion.sql`, `20250331000010_phase7_cu.sql` in `backend/supabase/migrations/`) so `Lion BI PR fast feedback` turns green on the Phase 1 PR.
   - Confirm **`0A.1–0A.4`** (v1 scope, final domain/product name, free pilot vs paid day-one, proprietary `LICENSE`) and start **`Phase 0B`** external procurements (Apple Developer ID, Windows code-signing cert, Intuit prod keys, Stripe live activation, SendGrid sender, domain, legal review).
2. **Merge Phase 1 Consolidation PR (`Step 1.4`) & Tidy PR Backlog (`Step 1.5`):**
   - Once every check on the `claude/elegant-keller-br7hif` → `claude/secretaryai-tech-spec-lqBZj` PR is green, **Owner clicks Merge** (`Step 1.4`), then engineering closes the superseded PRs with links to the merge commit (`Step 1.5`).
3. **Prepare Production Deployment Runbook (`Step 2.1`):**
   - Rewrite `docs/DEPLOY_CHECKLIST.md` as a step-by-step non-developer production setup guide locking the exact production migration manifest and `secretary_runtime` / `secretary_registrar` least-privilege roles.
