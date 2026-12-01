# PR #108 review: what is already on the main branch, and what was missing

**Date:** 1 December 2026
**Reviewed:** PR #108 "Launch-readiness fixes" (branch `claude/focused-allen-ayzjte`,
17 commits from 10–11 November 2026).
**Compared with:** the main (default) branch `claude/secretaryai-tech-spec-lqBZj`
at commit `79fa639`, after the big merge of PR #235.
**Nothing live was touched.** No Supabase or Railway project was used. PR #108 was
not merged or closed; that is your decision.

## The short answer

- PR #108 was written in parallel with the work that became the main branch, so
  most of its code does not exist on the main branch word for word. But **most of
  its protections do**, often rebuilt in a different (and sometimes stronger) way.
- **11 security protections were really missing.** One was serious: one company
  could connect another company's QuickBooks Desktop and read its books. All 11
  are now fixed in one new pull request, each as its own small change with a
  test that fails on the old code and passes on the new code.
- **A handful of items need your decision.** Three are security items that need
  a database change, and the rest are new product features or screens.

## How to read the table

| Word | Meaning |
|---|---|
| **Present** | The main branch already protects against this (sometimes built differently). |
| **Fixed here** | It was missing. The new pull request adds it, with a test. The number is the fix number in the list further down. |
| **Your decision** | It was missing, but it changes the database, the product or the screens, so it was not added without you. |
| **Not needed** | The main branch works differently, so the problem PR #108 fixed cannot happen there. |

## The table

| # | What PR #108 fixed (in plain words) | Result on the main branch |
|---|---|---|
| | **Keeping companies apart** | |
| 1 | A company must only be able to connect **its own** QuickBooks Desktop, and only the owner may see the connection ID | **Fixed here (1).** A company owner who obtained another company's connection ID could type it in and read that company's books, and every role could see the ID. |
| 2 | QuickBooks and Conductor notices ("webhooks") only update the one company they belong to, using their own secret | **Present** (rebuilt) |
| 3 | Connectors, their sync history and workflow runs only ever see their own company | **Present** |
| 4 | The database itself refuses the same QuickBooks connection on two companies | **Your decision** (database change). Fix 1 already blocks it in the app. |
| | **Who can do what inside a company** | |
| 5 | "View all" is not a master key; billing is owner-only; purchase-order drafts need the right role | **Present** |
| 6 | Only the owner may connect or disconnect QuickBooks Online and Gmail | **Fixed here (2).** A viewer could disconnect QuickBooks or switch it to a different QuickBooks company. |
| 7 | Only an approver (owner or manager) may cancel a workflow | **Fixed here (10)** |
| 8 | Screen control ("computer use") is approver-only | Start, approve and reject: **Present**. The status page: **Fixed here (11)**. Screen control stays switched off in v1. |
| 9 | Lola's chat does not show money figures to roles that may not see them | **Present** (stricter than PR #108) |
| 10 | Sales reps see only the customer accounts assigned to them | **Present**: a rep sees no account until one is verifiably assigned. PR #108's screen and table for assigning accounts: **Your decision**. |
| | **Signing in and staying signed in** | |
| 11 | Logging out really ends the session; a used refresh token cannot be used again | **Fixed here (3).** A logged-out token could be swapped for a fresh session for up to 7 days. |
| 12 | Two-factor codes: limited guesses per account, and each code works once | **Fixed here (4)** |
| 13 | Error text from Intuit or Google is never copied into our web links or logs | **Fixed here (9)** |
| 14 | If the session store (Redis) is down, nobody gets in; the QuickBooks and Google connection hand-off works once; refresh is one-time | **Present** |
| 15 | Removing a person, or changing their role or password, ends their sessions at once | **Present** on staging, where team management exists (checked on every request). Elsewhere the change takes effect when the session renews, within the hour. |
| 16 | Working password hashing, clear form errors, password reset and change, team invitations | **Present** (the main branch has its own versions) |
| 17 | Web sign-in kept in a secure browser cookie, with protection against forged requests | **Your decision** (large change to sign-in and the web app) |
| 18 | New accounts must confirm their email before the first sign-in | **Your decision** (product choice) |
| 19 | How fast sign-in answers does not reveal whether an email has an account | Not added: sign-up already says "Email already registered", so this alone would hide nothing. |
| 20 | Unexpected errors show a general message instead of internal detail | The main branch deliberately shows these messages (a test checks it). **Your decision.** |
| | **Approvals** | |
| 21 | The company's rules are checked and fail safe; one approval can never send twice | **Present** (stronger: approving and queueing happen in one database step) |
| 22 | A draft can only be rejected while it is still waiting | **Fixed here (7).** A late "reject" could hide an email that was already approved and queued. |
| 23 | Record what really happened after approval; "needs checking" list; purchase orders only from exact item lines | **Not needed**: the main branch never sends from the approve button, and approving a purchase order does nothing automatic. |
| | **Audit trail (the activity log)** | |
| 24 | The activity log cannot be changed or deleted, enforced by the database | **Your decision** (database change). Today the server's master database key could edit it. |
| 25 | Activity-log rows are written correctly | **Present.** Rows are written (checked on a throwaway local database); one label is filled in wrongly, which is cosmetic. |
| 26 | Automatic emails (like the morning briefing) are recorded | **Present** (built differently) |
| | **Database** | |
| 27 | One source for the database layout, security on every table, automatic layout checks | **Not needed / Present**: the main branch has its own verified 46-file layout and checks. |
| | **Outlook and email** | |
| 28 | Connect Outlook with Microsoft sign-in: owner-only, tokens encrypted, refreshed tokens saved | **Present** (staging only for now) |
| 29 | When Lola drafts an email reply, the incoming email is treated as untrusted text | **Fixed here (8).** An email could steer the drafted reply. |
| 30 | Replies sent inside the original email thread | **Not needed**: direct sending is switched off on the main branch. |
| | **QuickBooks Desktop helper (the separately installed connector)** | |
| 31 | The helper is off unless the operator turns it on | **Fixed here (5).** It needs the master Conductor key, which opens every company's QuickBooks Desktop. |
| 32 | Install secret: stored scrambled; works once; expires after 24 hours | Scrambled: **Present**. Works once: **Fixed here (6)**. Expiry: **Your decision** (database change). |
| 33 | The helper can never write to QuickBooks; its key file is private | **Present** |
| 34 | Only the owner can register the helper; each task goes to exactly one helper | Not added: small remaining risk now that the helper is off and secrets work once (see list below). |
| | **Billing, notices, encryption** | |
| 35 | Separate encryption key; paywall switch; no pretend checkout link; the Refresh button no longer re-sends the briefing email | **Present** |
| 36 | New companies get a 14-day free trial | **Your decision** (step 0A.3, free pilot or paid) |
| | **Web app** | |
| 37 | A browser security policy, so the site only runs its own scripts | **Your decision**: recommended, but it must be tried in a browser on staging first. |
| 38 | New screens: team page, password and invite pages, purchase-order form, sales-rep picker, "needs checking" list | **Your decision** (product and screens; the main branch has its own team and password pages) |
| 39 | Styling build fix, library updates, desktop build step in CI | **Not needed / Present** (newer versions on the main branch) |
| | **Other** | |
| 40 | Low-stock alert emails really go out; the QuickBooks Desktop wizard finishes the setup; workflows carry out their steps | **Your decision** (missing, but these are features, not security) |

## The 11 fixes in the new pull request

Each fix is one commit with its own test file in `backend/tests/`. "Before" is the
main branch as it was; "after" is with the fix.

| Fix | What it does | Test file | Before → after |
|---|---|---|---|
| 1 | A company can only attach its own QuickBooks Desktop connection; the ID is shown to the owner only | `test_qbd_connection_ownership.py` | 10 of 17 fail → all pass |
| 2 | Only the owner can connect or disconnect QuickBooks Online and Gmail | `test_oauth_integrations_owner_only.py` | 20 of 45 fail → all pass |
| 3 | Logout and one-time refresh last for the whole 7-day refresh window | `test_logout_survives_refresh_window.py` | 3 of 4 fail → all pass |
| 4 | Two-factor codes: 5 tries per account per 5 minutes, each code works once | `test_totp_throttle_and_single_use.py` | 3 of 4 fail → all pass |
| 5 | The QuickBooks Desktop helper is off unless `LOCAL_CONNECTOR_ENABLED=true` | `test_local_connector_off_by_default.py` | 6 of 8 fail → all pass |
| 6 | A helper install secret works for one installation only | `test_connector_install_secret_single_use.py` | 2 of 2 fail → all pass |
| 7 | A draft can only be rejected while it is still waiting | `test_reject_only_pending.py` | 2 of 3 fail → all pass |
| 8 | Lola's reply drafts treat the incoming email as untrusted text | `test_draft_reply_prompt_untrusted.py` | 3 of 3 fail → all pass |
| 9 | Provider error text is never copied into our links or logs | `test_oauth_callback_error_reflection.py` | 4 of 6 fail → all pass |
| 10 | Only an approver can cancel a workflow | `test_workflow_cancel_requires_approver.py` | 3 of 9 fail → all pass |
| 11 | Only an approver can watch a screen-control session | `test_computer_use_status_requires_approver.py` | 3 of 5 fail → all pass |

The tests that pass "before" check things that already worked (for example, the
owner can still connect QuickBooks), so each fix is shown not to break normal use.

## Decisions for you

**Security items that need a database change.** These change the database layout,
so they need a separate reviewed migration and your approval to apply. The easiest
moment is when the production database is created (Phase 2).

1. **Lock the activity log** so nobody, including the server, can edit or delete
   entries. Recommended.
2. **Make each QuickBooks connection unique** to one company at the database level
   (fix 1 already does this in the app). Recommended.
3. **Make helper install secrets expire** after 24 hours. Only matters if the
   helper is ever switched on.

**Other security items.**

4. **Browser security policy** for the website. Recommended; it needs a short
   browser test on staging, because a policy that is too strict can blank the site.
5. **Secure-cookie sign-in for the website** (keeps the sign-in out of reach of
   scripts). Worth doing, but it is a large change and needs its own pull request.
6. **General messages for unexpected errors** instead of internal detail. Optional;
   the main branch shows these messages on purpose today.
7. **Owner-only helper registration.** Low risk now; only matters if the helper is
   switched on.

**Product and screens.** Assigning customer accounts to sales reps; email
confirmation at sign-up; the 14-day free trial (step 0A.3); low-stock alert
emails; finishing the QuickBooks Desktop wizard (QuickBooks Desktop is planned
for v1.1); workflows that carry out their steps; and the new screens from PR #108.

**PR #108 itself.** Recommendation: once the new pull request is merged, close
PR #108 with a link to this document. Everything still useful in it is either
already on the main branch, fixed in the new pull request, or listed above.

## What you need to do

1. Open the new pull request on GitHub (link in the summary from Claude).
2. Read the summary at the top and this document.
3. When the checks are green, click **Merge**.
4. Only if you want staging to test the QuickBooks Desktop helper once staging
   runs the main branch: in Railway, open the staging backend service, click
   **Variables**, click **New Variable**, enter `LOCAL_CONNECTOR_ENABLED` with the
   value `true`, then click **Deploy**. Production should leave it off.
5. Decide whether to close PR #108 (recommended after step 3).

## What was checked, and what was not

- **PASS:** full backend test suite with a local Redis: 4,153 passed, 1 skipped
  (before: 4,047 passed, 1 skipped; the difference is the 106 new tests).
- **PASS:** all 11 new test files were also run against an untouched copy of the
  main branch and failed there with the counts in the table above.
- **PASS:** the security "mutation" check in `scripts/mutation_phase4.py` (each
  guarded protection is still caught by a test when it is removed).
- **PASS:** the activity-log label check (item 25) on a throwaway local PostgreSQL
  database.
- **NOT RUN:** anything against staging or production, the web app in a browser,
  and the database items above (not changed).
- **Follow-up:** fix 1 stops new cross-company QuickBooks Desktop connections. If
  any company was connected to another company's ID before this fix, it stays
  connected. QuickBooks Desktop is not in v1, so this is unlikely, but a one-time,
  read-only check of existing companies is recommended.
