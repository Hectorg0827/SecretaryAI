# SecretaryAI — Action plan to launch

**Written 30 Nov 2026**, checked that day against GitHub, Railway and Supabase
(read-only). This replaces the step order in `docs/ROADMAP_TO_GA.md`
(17 Oct), which is out of date. The finish line and its 15 checks stay the same.

---

## The finish line

The product is complete when this sentence is true:

> A non-technical importer, on their own Windows or Mac computer, can download
> the app, install it, sign in, connect their real QuickBooks, receive a correct
> morning briefing, and be charged for it — without anyone from the team
> touching their machine.

`docs/ROADMAP_TO_GA.md` breaks this into 15 yes/no checks. **Today 1 of 15 is
done** (Check 11: automated tests green on the default branch) and 3 are partly
done. The scoreboard is at the end of this file.

## Where things stand (updated after Phase 1 merge)

- **All consolidated code is now on the default branch**
  (`claude/secretaryai-tech-spec-lqBZj`, merge commit `79fa6399`): 4,036+
  backend tests pass, `CI` and `CodeQL` (`0` alerts) are green on the default
  branch, and the 56-file production database schema passes on a clean local
  PostgreSQL 17 database.
- **The pull request backlog is clean.** Down from **111** open PRs to **9**
  open PRs (`#81, #105, #108, #124, #126, #146, #149, #177, #178`), with all
  deferred `v1.1` branches preserved safely on GitHub.
- **Only a test ("staging") setup exists.** Railway project `SecretaryAI-Staging`
  and Supabase project `SecretaryAI-Staging`. Staging was last redeployed on
  29 Nov from `charming-pasteur-lcflqm`.
- **There is no production** server, database or web address.
  `secretaryai.com` and `api.secretaryai.com` don't exist on the internet.
- **No installers are published.** The only public release (v1.0.0, June) has
  no files. v1.0.1–v1.0.5 are unpublished drafts.
- **Every launch gate** in `docs/LION_BI_ENGINEERING_HANDOFF.md` (G0–G6) stays
  BLOCKED, PARTIAL, or NO-GO until production is live and proven.

## How to use this plan

- Go phase by phase. Each phase needs the one before it, **except Phase 0B**:
  start those purchases today, because they take days or weeks.
- Each step says who does it:
  - **You** — needs your account, card, signature or decision.
  - **Claude** — a Claude session can do it.
  - **Both** — Claude prepares it and you approve or click.
- Tick the boxes as you go (edit this file, or ask Claude to tick them).
- For Claude steps, copy the **ready-to-paste instruction** into a new session.

---

## Phase 0 — Decisions and long waits (this week)

### 0A. Decisions only you can make

- [ ] **0A.1 What goes into version 1?** The code now covers far more than the
  finish line needs, and every extra module brings its own sign-offs.
  *Recommendation:*
  - **In v1:** sign-up and sign-in, QuickBooks Online connection, dashboard and
    the Insights sales report (it only reads QuickBooks), the morning briefing email,
    Lola answering questions, and the paid plan.
  - **Switched off in v1:**
    - Logistics — still marked "do not release": a company deletion can wipe
      its logistics history.
    - Compliance price posting — needs a lawyer.
    - Company erasure.
    - WhatsApp — waiting on Meta approval.
    - QuickBooks Desktop helper — it isn't in the installer.
    - Computer-use — bug #53 not yet proven fixed.
    - The receivables (AR) preview — stays owner-only.
  - **Email inbox (Gmail/Outlook):** in v1 only if it passes the Phase 4 test.
  - **Phone app:** later. Phones can use the website for now.
- [ ] **0A.2 Product name and web address.** The code and documents say both
  "SecretaryAI" and "Lion BI". The address gets built into the installers, so
  decide before Phase 3. If you don't own `secretaryai.com`, buy it or pick
  another name.
- [ ] **0A.3 Free pilot or paid from day one?** Billing can be switched off for
  a pilot. *Recommendation:* a free pilot with 1–3 friendly customers, then turn
  payment on once they confirm the briefing numbers. Checks 8 and 9 still have
  to be proven before the product counts as complete.
- [ ] **0A.4 License:** closed (proprietary) or open source? See
  `docs/LICENSE_DECISION.md`. *Recommendation:* proprietary.
- [x] **0A.5 Approve a one-time exception for 11 old database files.** This is
  explained in step 1.3. *Recommendation:* approve. *(Approved 30 Nov.)*

### 0B. Start these today — they take days or weeks

| | What | Where | Rough cost | Rough wait |
|---|---|---|---|---|
| - [ ] | Apple Developer Program (signs the Mac app) | developer.apple.com/programs | $99 a year | days (identity check) |
| - [ ] | Windows code-signing certificate | a certificate provider | ~$200–400 a year | days to weeks (business check) |
| - [ ] | Lawyer review of the Terms and Privacy drafts | `docs/TERMS_OF_SERVICE_DRAFT.md`, `docs/PRIVACY_POLICY_DRAFT.md` | varies | days to weeks |
| - [ ] | QuickBooks Online **production** keys | developer.intuit.com → your app | free | days (Intuit may send a questionnaire) |
| - [ ] | Stripe account activated for live payments | stripe.com | a % per payment | 1–3 days (business check) |
| - [ ] | SendGrid sender verified (sends the briefing email) | sendgrid.com | free tier to start | hours |
| - [ ] | Web address (domain), if you need one | any domain seller | ~$10–50 a year | minutes |
| - [ ] | Find **one** pilot importer who uses QuickBooks Online | your network | — | unknown, so start now |

Costs and waits are estimates. Check the seller's page before you pay.

---

## Phase 1 — Put all the work in one place and get the tests green (about 1 week)

**Why first:** everything after this ships *one* version of the code. Right now
it's spread across 111 pull requests and many branches.

*(A pull request, or PR, asks to merge one branch into another. The safety
checks and automated tests run on it before anything is merged.)*

- [x] **1.1 Claude — open one PR:** `claude/elegant-keller-br7hif` → the default
  branch `claude/secretaryai-tech-spec-lqBZj` (**PR #235**). This is the right base: it's
  where a finished product has to end up. It's a straight-line update with no
  conflicts. It also makes the automated tests (CI) run on the newest code for
  the first time; until now they only ran on PRs and the default branch.
- [x] **1.2 Claude — fix anything the tests show red.** On the default branch
  (17 Oct), the last known failures were the desktop code check ("clippy") and
  the dependency security audit. Verified on PR #235: `Desktop native (fmt / clippy / test)`,
  `Dependency audit` (`0` advisories), `Backend (pytest)` (`4,032` passed), and
  `Finance canonical 46-migration replay` all pass; updated stale pre-Vite-8 SHA-256
  pins in `desktop-lockfile-candidate.yml` and `frontend-lockfile-candidate.yml`.
  Only Step 1.3 (`Lion BI PR fast feedback` on the 11 legacy migrations) remains
  awaiting your `0A.5` approval.
- [x] **1.3 You decide, Claude does — the 11 old database files.** The merge
  guard blocks the PR because 11 database setup files from early 2025 were
  edited on 24 Oct, to tighten who can read and change data. In practice this is
  safe: staging recorded the tightened versions under new numbers, and no
  production database exists yet. *Recommendation:* Claude adds a narrow
  exception for exactly these 11 files, locked to their current content with a
  fingerprint, so any other or future edit is still blocked. Needs your "yes"
  (decision 0A.5). *(Done 30 Nov after your yes: the exception lives in
  `scripts/check_lionbi_change_hygiene.py`. Tests prove it only accepts these 11
  files at their current fingerprint and still blocks everything else.)*
- [x] **1.4 You — merge the PR** (one button on GitHub) once every check is
  green. Merging is your approval; Claude doesn't do it. *(Done: PR #235 merged
  into `claude/secretaryai-tech-spec-lqBZj` at `79fa6399`, with default-branch
  `CI` run `46567215443` and `CodeQL` run `46567215426` both green.)*
- [x] **1.5 Claude — tidy the PR list.** *(Done: 102 PRs closed with explanatory
  notes and zero deleted branches — 64 merged ancestors, 15 contained/superseded
  drafts, 5 superseded Dependabot PRs, and 18 deferred `v1.1` Gmail/Logistics
  drafts. Only **9** PRs remain open for individual review: `#81, #105, #108,
  #124, #126, #146, #149, #177, #178`.)*
  - Close the 64 PRs that are already included, each with a note pointing to
    the merge.
  - Review the other 47 one by one: bring over anything still needed, close the
    rest.
  - The 5 old automatic dependency PRs (#68, #70, #71, #73, #89) are probably
    replaced by the newer upgrade. Claude checks each one.
  - The Lola Chief-of-Staff Gmail stack (#151, #153–#162, #166, #168, #172,
    #192, #195) waits for a later version.
- [x] **1.6 Claude — add on/off switches** for the modules that aren't in v1.
  Logistics and Compliance have no switch today (they're always on), and
  computer-use is on by default. Set them all to off. *(Done: `LOGISTICS_ENABLED=false`, `COMPLIANCE_ENABLED=false`, `COMPUTER_USE_ENABLED=false` in `backend/app/config.py`, enforced on routers and Lola chat helpers. The website now also hides the Logistics and Compliance menu entries and Lola home shortcuts when they're off, and sends old bookmarks home.)*
  - **Staging note:** staging still runs `claude/charming-pasteur-lcflqm`, which
    has no switches. When staging moves to this code, set
    `LOGISTICS_ENABLED=true` and `COMPLIANCE_ENABLED=true` on staging's Railway
    services if you still want to test those modules there. Production leaves
    them off.
- [x] **1.7 Everyone — one branch from now on.** All future work starts from the
  default branch and merges back into it. Long chains of draft PRs stacked on
  each other are what created the 111 open PRs. *(Written into `GEMINI.md` and
  a new `CLAUDE.md`, the rule files AI sessions read at the start. After 1.4, you
  or Claude, with your OK, also point staging's Railway deploys at the default
  branch, so what gets tested is what ships.)*

**Phase 1 is done when:** the default branch has all the work, CI is green on
it, fewer than ~10 PRs are open, and the v1-off modules are switched off.

> **Ready-to-paste instruction (Phase 1):**
> Read `docs/ACTION_PLAN_TO_LAUNCH.md` and do the Claude steps of Phase 1
> (1.1, 1.2, 1.5, 1.6). Open the PR from `claude/elegant-keller-br7hif` into
> `claude/secretaryai-tech-spec-lqBZj`, and bring in any newer commits from
> `claude/charming-pasteur-lcflqm` first. [Add this line only if you approve
> 0A.5: "I approve step 1.3: a fingerprint-pinned exception for exactly the 11
> legacy migration files."] Do not merge the PR. Do not apply anything to any
> live Supabase or Railway project. Report each step as done or blocked, with
> evidence.

---

## Phase 2 — Set up production (your time: about 2–3 hours; after Phase 1)

- [x] **2.1 Claude — refresh the deploy guide.** `docs/DEPLOY_CHECKLIST.md` was
  written on 17 Oct. *(Done: guide rewritten, exact 56-file production migration
  list proven both in local PostgreSQL 17 CI and on hosted Supabase PostgreSQL
  17.12 preview branch `nekkxmkptxzlyzfkzbbq` — `85/85` RLS tables, `56/56`
  migrations, `0` client `TRUNCATE`, `0` `companies`/`logistics_events` `DELETE`,
  and both `secretary_runtime` and `secretary_registrar` verified; see
  `docs/ops/finance_canonical_replay_20261119/HOSTED_56_EVIDENCE_20261201.md`.)*
  - **Database setup is out of date.** Its "paste 9 files by hand" step has been
    replaced by a tested replay. Both the 46-file core (28 Nov) and the full
    **56-file production set** (1 Dec, `85/85` RLS tables) have passed on a
    throwaway hosted Supabase PostgreSQL 17.12 database.
  - **Pick one exact file set.** Exact 56-file ordered list written in
    `docs/DEPLOY_CHECKLIST.md` Part A and proven on hosted Supabase PostgreSQL
    17.12.
  - **Least privilege from day one.** `docs/DEPLOY_CHECKLIST.md` Part A & C wire
    `secretary_runtime` (`SECRETARYAI_ENFORCE_RUNTIME_DB_ROLE_AUDIT=true`) for
    routine database checks and `secretary_registrar`
    (`SECRETARYAI_RESTRICTED_REGISTRAR_ENABLED=true`) for sign-ups — never the
    master `postgres` key.
- [ ] **2.2 You — create a new production database** in Supabase, separate from
  staging. Use the paid plan, which includes daily backups (about $25 a month).
  Pick the region closest to your customers.
- [ ] **2.3 Both — build the database.**
  - Claude runs the "is it empty" check.
  - Claude applies the schema, only with your explicit OK in that session.
  - Claude re-runs the safety checks afterwards.
- [x] **2.4 You — create a Railway production project** *(done; all five
  services were online on 2026-12-23)* with the same services
  staging already runs: website, server (API), background worker, scheduler and
  Redis. Staging's monthly bill is a good guide to the cost.
- [ ] **2.5 You — paste in the settings and keys** using the refreshed checklist
  (Part C). Claude can tell you exactly which value goes where; never paste a
  key into a chat.
- [x] **2.6 You — point the web address** *(done: `api.lionbi.app` and
  `app.lionbi.app`)*: `api.<your domain>` → the server,
  `app.<your domain>` → the website. Railway shows the exact records to add at
  your domain seller.
- [x] **2.7 Both — prove it's alive (check 1).** *(Done 2026-12-23: every
  `scripts/smoke_test.sh` check passed on `https://api.lionbi.app`, except the
  DNS step, which can't run in Claude's sandbox; Railway confirmed DNS.)*
  - **In a browser:** open `https://api.<your domain>/health` and look for
    `"status":"ok"`.
  - **Full test:** `scripts/smoke_test.sh` must print `RESULT: GREEN`.
  - **Network note:** Claude's cloud sandbox can't reach Railway addresses
    today. Claude can ask to allow your production address (you get an approval
    prompt).
- [ ] **2.8 Both — down alert (check 15).** Set up an uptime alert that emails or
  texts you when `/health` fails. Then switch the server off for a minute on
  purpose and confirm the alert arrives.
- [ ] **2.9 Both — restore drill (check 14).** Follow `docs/BACKUP_RESTORE.md`:
  restore a production backup into a throwaway project, compare the records,
  delete the copy. Write the result in `docs/BACKUP_DRILL_EVIDENCE.md`. Do it
  now, while it's cheap and empty, and again after real customers arrive.

> **Ready-to-paste instruction (Phase 2 prep):**
> Read `docs/ACTION_PLAN_TO_LAUNCH.md` and do step 2.1. Rewrite
> `docs/DEPLOY_CHECKLIST.md` for a brand-new production setup, as numbered
> clicks for a non-developer. Name the exact migration files production gets,
> and the restricted database login the app must use. Do not create or change
> any live project.

---

## Phase 3 — Installers people can download (your time: about 30 minutes plus waiting)

Needs Phase 2 green. The server address is built into the installers, so
building them against a server that isn't working wastes them.

- [ ] **3.1 You — add the signing certificates** to GitHub as secrets when they
  arrive. The exact names (`APPLE_CERTIFICATE`, `WINDOWS_CERTIFICATE` and
  others) are in `docs/RELEASE_RUNBOOK.md`. Also add `TAURI_SIGNING_PRIVATE_KEY`
  so automatic app updates work. The release job turns signing on by itself.
- [ ] **3.2 You — set `API_URL`** to your production server address
  (`docs/DEPLOY_CHECKLIST.md`, Part E).
- [ ] **3.3 You — run "Release Desktop App"** on GitHub's Actions tab with the
  next version (for example `v1.0.7`).
- [ ] **3.4 You — check the 4 files are on the draft release, then publish it**
  (check 2). Publishing is one-way: the files can't be changed afterwards.
- [ ] **3.5 Both — install on a clean Windows PC and a clean Mac** (checks 3, 4
  and 12): no security warning, the app opens, sign-in works. Record your screen.

If the certificates are late, you can publish unsigned installers for 1–3
friendly pilot customers; they'll see a warning on first launch. Don't do this
for a public launch.

---

## Phase 4 — Prove the whole customer journey (1–2 weeks, with a pilot customer)

- [ ] **4.1 Claude — automatic end-to-end test** against the live server:
  sign up → sign in → dashboard (check 5). Plus a basic check of each outside
  service (QuickBooks, email).
- [ ] **4.2 You + pilot — the pilot installs the app**, signs up and connects
  their real QuickBooks Online (check 6).
- [ ] **4.3 You + pilot — the next morning's briefing arrives**, and the pilot
  confirms the numbers match QuickBooks (check 7). Claude can compare the
  numbers too, read-only.
- [ ] **4.4 Both — paywall proof:** an unpaid test account is refused and a paid
  one gets in (check 8).
- [ ] **4.5 You — one real card payment,** and the money shows in Stripe
  (check 9). It can be your own card, refunded afterwards.
- [x] **4.6 Claude — close the 4 known open bugs** (check 13; listed in
  `docs/PRODUCTION_READINESS.md`). Done 2026-12-23, proven with real Redis and
  two server copies on a test machine. The fixes are live; the proofs were not
  repeated on the live server:
  - **#53:** approvals work across two server copies. Computer-use stays
    switched off in version 1.
  - **#54:** when Redis goes down nobody gets in, and after it restarts
    everyone signs in again, so a logged-out session can't come back.
  - **#55:** no plain-text connector secrets in production or staging, and the
    database refuses them.
  - **#56:** QuickBooks write tasks stay blocked.

> **Ready-to-paste instruction (Phase 4):**
> Read `docs/ACTION_PLAN_TO_LAUNCH.md` and do step 4.1 against the
> production server `https://api.<your domain>`. Use only test accounts you
> create, read QuickBooks only, and report each check as passed or failed with
> evidence.

---

## Phase 5 — Legal and go-live

- [ ] **5.1 You — get lawyer-approved Terms and Privacy Policy.**
- [ ] **5.2 Claude — publish them** on the website, link them from sign-up and
  settings, and add the LICENSE file (check 10).
- [ ] **5.3 You — final sign-off.** Go through the 15 checks below. When every
  one is ✅, launch.

## After launch (version 1.1 and later)

Turn modules on one at a time, each with its own proof:

- **Logistics:** fix the company-deletion problem first.
- **Compliance price posting:** after legal review.
- **WhatsApp:** after Meta approval.
- **QuickBooks Desktop:** through Conductor.
- **Lola's Gmail work:** the Chief-of-Staff PR stack listed in step 1.5.
- **Phone app:** add its publishing settings (`eas.json`) and app-store accounts.
- **Computer-use.**

---

## Scoreboard — the 15 checks (30 Nov)

| # | Check | Now | Closed in |
|---|---|---|---|
| 1 | Live server at a stable address answers `/health` | ✅ `https://api.lionbi.app`, 2026-12-23 | Phase 2 |
| 2 | Download page serves Mac and Windows installers | ❌ drafts only | Phase 3 |
| 3 | Installs on a clean Windows PC | ❌ | Phase 3 |
| 4 | Installs on a clean Mac | ❌ | Phase 3 |
| 5 | Sign-up and sign-in on the live server | ❌ staging only | Phase 4 |
| 6 | Real customer's QuickBooks connects | 🟡 Intuit test data only | Phase 4 |
| 7 | Briefing email numbers match QuickBooks | ❌ | Phase 4 |
| 8 | Unpaid accounts are refused | 🟡 in the code, not proven live | Phase 4 |
| 9 | A real card is charged | ❌ | Phase 4 |
| 10 | Terms and Privacy published and linked | ❌ drafts only | Phase 5 |
| 11 | Automated tests green on the default branch | ✅ green on `claude/secretaryai-tech-spec-lqBZj` (`79fa6399`) | Phase 1 (Done) |
| 12 | Signed installers, no security warning | ❌ needs certificates | Phase 3 |
| 13 | Serious known bugs closed | ✅ closed 2026-12-23 (`docs/PRODUCTION_READINESS.md`) | Phase 4 (Done) |
| 14 | Backup restore drill done | ❌ not done | Phase 2 |
| 15 | Someone is alerted when the server is down | ❌ | Phase 2 |

## Rough timeline

These are estimates, not promises. The longest waits are outside the code.

| Phase | Rough length | What it waits on |
|---|---|---|
| 0 | this week | your decisions; purchases started |
| 1 | about 1 week | your OK for step 1.3 and the merge |
| 2 | about 1 week | your 2–3 hours of setup |
| 3 | 1–3 weeks after buying the certificates | Apple and Windows certificates |
| 4 | 1–2 weeks | a pilot customer |
| 5 | depends | the lawyer |

**If the Phase 0B purchases start this week, a realistic finish is about 4–8
weeks.**

## Things to avoid

- **Don't turn staging into production.** Build production fresh: staging uses
  a master-level database login, and its database history was patched by hand.
- **Don't publish installers before the production server is green.**
- **Don't start new long chains of draft PRs** until Phase 1 is done.
- **Don't let any session change a live database** (staging or production)
  without your explicit OK in that session.
