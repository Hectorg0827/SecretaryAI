# Lola private watches

[PR #256](https://github.com/Hectorg0827/SecretaryAI/pull/256) adds a private, opt-in briefing to Lola Home in the web application. The pilot is disabled by default. The release decision remains **NO-GO**.

## What to try

1. Sign in as an eligible owner or manager in the isolated pilot. Type “Lola, watch New Jersey price-list updates for Ta’mo en Alta” on Lola Home or in its conversation. Existing voice dictation can fill the same input. Use “New watch” for a request the recognizer misses.
2. Review the goal, state, focus, check type, hour in Eastern time and optional last day. Confirm explicitly. A single state and source category belong to each watch. Create a new watch to change scope. “Edit schedule” updates the wording, hour and end date.
3. Open the saved watch. An initial agency or industry scan records the baseline. Subsequent changes can appear in the private briefing. The briefing shows up to three routine items at a time plus urgent items. Unmatched notices remain available under their watch. Expand the source and check dates and evidence before acting.
4. Try “Prepare checklist” or “Draft email.” Edit the draft and save. “Later” brings the item back at the next briefing. “Useful” and “Not relevant” adjust ranking within that watch. Silence has no effect. Dismissal is reversible and unavailable for urgent items. A new material change can reopen an issue while preserving the preceding draft.
5. Pause or resume a watch as needed. The end date is inclusive in Eastern time. Remove requires a second confirmation and a company policy explicitly permitting destructive removal. The default is deny. Pause keeps the stored drafts. Nothing in this flow sends mail or messages, files reports, changes inventory or writes to accounting.

## Evidence and limits

| Check | How it works | Limits |
| --- | --- | --- |
| Agency notices | Approved NJ ABC notices and price-list indexes, NY SLA guidance and FL ABT notices. Compare titles and document versions, with dated links and page excerpts when readable. | The first three direct, query-free PDF links per index can be checked. Text extraction covers up to 4,000 characters on each of the first three pages. Other links have title coverage only. Review any gap or change in the original publication. No determination of legal effect or deadlines. |
| NJ file review | Upload a values-only working copy as UTF-8 CSV or XLSX. Test a changed file for smart punctuation, accented characters or hidden spaces. | 1.5 MB, 5,000 total rows, 128 columns. Retains fingerprints, counts and up to 12 flagged coordinates. A replacement must match the original layout to clear automatically. A clear text check says nothing about acceptance of a filing. |
| Brand news | Match the entered phrase in Beverage Industry new-product headlines. | No inference of local rights, distribution or sales. |
| Inventory | Read the current company's fresh dashboard snapshot. Newly critical or out-of-stock items can surface immediately after a scan. | The snapshot covers part of inventory. Missing items cannot establish a restock. Check quantities and open orders independently. |
| Pricing | Enter supplier, transfer and delivery costs per case, units, shelf target, gross margin and minimum store margin. Round wholesale upward to cents. Re-evaluate on resubmission. A week-old quote that met targets gets one review prompt. | Planning inputs only. No automatic supplier or mailbox access. A $53 case plus $2 and $7 at 32% yields $91.18 wholesale. Twelve units at $6.99 total $83.88, a $7.30 shortfall. |

## Operating the pilot

- Run independent code and schema review first. Use a disposable database with synthetic users, separate from shared staging and production. Apply the reviewed pilot migrations in order, `supabase/migrations/20261216184500_lola_private_watches.sql` then `supabase/migrations/20261217123000_lola_watch_scope.sql`. Keep the services disabled until both are verified. Check `scripts/test_lola_watches.sql` and the full schema workflow. No credentials or live records belong in fixtures.
- The pilot database starts with no permitted company. An operator must insert one verified project reference and the synthetic company UUID into `lola_pilot.scope(project_ref, company_id)` on the isolated target only. The backend cannot edit this mapping. Never reuse a production or shared staging key. Direct browser and service-role table access are revoked. Only the server can call the scoped function. Missing or incorrect scope blocks all watch operations.
- On an approved isolated pilot, configure the API and dedicated cron with the same `SECRETARYAI_DEPLOYMENT_ENV=staging`, `SECRETARYAI_EXPECTED_SUPABASE_PROJECT_REF`, `LOLA_WATCHES_ENABLED=true`, `LOLA_WATCH_COMPANY_ID` (one canonical synthetic company UUID) and isolated Redis instance. Both require the Railway environment named `staging`. They reject the production, shared staging and reserved databases. Leave delivery, invitations, push and computer use off. Keep Intuit in sandbox mode.
- Schedule `python -m tasks.lola_watch_job` from the backend directory in its own Railway cron service every five minutes (`*/5 * * * *`). Run it once manually in that environment first. It runs the task synchronously under the Redis lock, returns only aggregate counters and exits. A nonzero status signals a failed run or unavailable work. Look at the individual watch for source gaps. The normal Beat scheduler also runs unrelated workflows and must stay off for this pilot. Leave the existing snapshot cron and dashboard queue unchanged.
- Each tick checks up to 40 due watches for the configured company. Inventory and failed source checks retry within an hour when the worker is healthy. Routine checks start about 15 minutes before the chosen hour. A queued check runs on the next eligible tick. An open page refreshes every minute.
- Public reads require `LOLA_PUBLIC_RESEARCH_ENABLED=true`. From the pilot backend, run `python -m app.proactive.source_check`. Incomplete checks exit nonzero. The pull request diagnostic separately reports GitHub runner connectivity without credentials, messages or database writes. Index counts measure retrieval only. Inspect publication coverage before relying on it. The reader uses fixed HTTPS hosts, no redirects, a 25-request batch budget, a 2.5 MB response limit and an elapsed-time budget. It shares only public reads within a batch. Failed checks retain earlier evidence and show a gap.
- Optional `LOLA_RANKING_ENABLED=true` uses the existing Claude classification model and Redis. Only public titles enter the model. Up to four attempts per company per UTC day, ten short titles per attempt and 50 output tokens. The model can select at most three indexes. Coverage shows a fallback if ranking fails or exhausts its allowance. Turn it off for zero model calls. These limits cap requests and tokens, not dollars.
- API requests require a signed user session, the existing billing and permission checks, an active employee and a policy decision. Server queries use both authenticated company and employee identifiers. The database independently requires a matching approved project and company. Each read, write and removal requires an active owner or manager. Due-work discovery returns only identifiers and revisions. The retry operation can only defer and revise an existing work item. The worker rechecks identity, subscription and policy. Versions reject stale changes. Each user can own 12 watches. Per watch, keep up to 60 findings and 60 recent events. Resolve older findings if capacity is exhausted.
- To stop the pilot, disable the dedicated cron, turn the three flags off, restart the API and confirm the routes reject access. Leave source records intact for the approved retention or removal process. No rollback requires dropping a shared table.

## Verification

Use the repository's normal backend test environment with Redis, the locked frontend install and the pinned Playwright Chromium runtime.

```sh
(cd backend && python -m pytest -q tests/test_lola_watches.py tests/test_paywall.py)
(cd frontend && npm run test -- src/components/lola/WatchDesk.ui.test.tsx && npm run build)
python backend/scripts/verify_lola_pilot.py --screenshots frontend/browser-artifacts
```

The browser replay uses the compiled web app, FastAPI routes, worker logic, a substituted user, an in-memory store and a simulated source. All browser traffic is intercepted. The signed-session integration test, SQL checks and optional ranking mock exercise separate boundaries. GitHub Actions publishes synthetic screenshots with the browser evidence.

Before broader access, verify two users in one company and one in another, authentication and revocation, live permitted pages, missing-source behavior, dedicated cron and Redis recovery across restarts, daylight saving changes and user controls in isolated staging. Review twenty rated findings for usefulness and separately audit suppressed items for missed changes. Obtain independent acceptance before any rollout. External delivery, unreviewed financial actions and filing are outside this pilot.
