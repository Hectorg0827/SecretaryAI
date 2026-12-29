# Reports command center — release gate

## Status
Draft UI candidate only. NO-GO for production promotion until individual QuickBooks access is enforced and verified. No production or shared database changes. Existing APIs and their RBAC are unchanged by this UI PR. They are not proof of parity with each employee's QuickBooks access.

## Observed architecture
- `get_adapter` in `backend/app/api/deps.py` uses a tenant/company-level accounting connection, not a per-employee QuickBooks connection.
- `sales_report.py` / `receivables.py` authorize Lion BI `view_financials` (owner, manager) and sales facts include multiple accounts. Frontend permissions or cached layout preferences cannot establish provider authorization.
- `ActiveSessionBoundaryMiddleware` rejects changed user roles at the server; preserve that check.
- Intuit OAuth scopes apply to the app's accounting entities, not an attestation of a specific employee's row-level QuickBooks access. Source: https://static.developer.intuit.com/output_html/qbo/docs/learn/scopes.html
- Intuit company Entitlements is a company feature list, not a per-user permission map: https://developer.intuit.com/app/developer/qbo/docs/api/accounting/all-entities/entitlements

## Required security contract before rollout
1. Resolve authenticated user, active company, connected source identity (QBO realm / QBD company identity), and current Lion BI role from authoritative server records. Never trust client-supplied roles or tenant filters.
2. Record per-user source permission evidence with scope, approver, verification time, expiry/revision and connection identity. Prefer source-supported permission lookup. Where provider per-user roles cannot be retrieved, require an authorized QuickBooks administrator to verify the exact access in QuickBooks; explicit manual evidence is not automatic synchronization. Unknown, stale, revoked, mismatched, or disconnected access => deny. No implicit owner/manager bypass.
3. Effective permission = active Lion BI capability ∩ verified QuickBooks capability ∩ tenant scope ∩ account/territory/transaction and field restrictions. If the source cannot prove a subset, withhold it rather than display a company total.
4. Apply the policy centrally to report catalog, metric APIs, existing /api/insights/**, dashboard financial summaries, underlying report queries, drilldowns, exports, Lola, and caches. Filter rows and fields before aggregation, never send broad facts to browsers for filtering. Bind cache to tenant, source, entitlement version, and permitted scope; never reuse company-wide data under a narrower scope. Recheck after provider calls before response; return no-store and clear stale views after revocation.
5. Customization only stores widget identifiers/order; remove unauthorized widgets on each layout load. Preference sync may later use a user-scoped RLS table; no metrics in browser storage. No custom report may introduce unauthorized joins or derived leak paths.
6. Repeat negative tests across QBO and QBD: sales rep vs another rep, owner without verified QuickBooks grant, manager with only AR, warehouse without margin, company switch, tampered URL/localStorage, old JWT, revocation during query, reconnect to another realm, cache poisoning, direct URL, export, aggregate inference, and Lola. Test positive permitted data against actual authorized provider records in isolated sandbox. No live data copied into fixtures.

## UI candidate
Existing role checks remain a minimum guard; owners/managers may view already-authorized Lion BI sales reports, back office may view existing account/inventory reports, sales reps and pricing roles see only role-admitted report links. This is not QuickBooks permission parity. The PR must stay draft until the missing server grant and row/field scoping are addressed. No claim of measured five-second load time. Client layout uses existing net sales definition, labels missing/partial data, preserves drilldowns and retains the old dashboard as a secondary page. AR needs a confirmed invoice currency and complete aging coverage; P&L/cash/AP figures need authoritative verified source contracts before inclusion.

## Release acceptance
- First usable real-data view p95 under 5 s measured with representative connected tenants, cold and warm; chart/filter drill p95 under 1 s when already loaded.
- Source timestamps and coverage visible. No fabricated zero, total, margin, or currency.
- Responsive desktop/phone acceptance; user-specific layout persistence and keyboard accessible controls.
- Authorization tests and independent security review PASS; staging provider verification PASS; explicit environment-scoped promotion authorization. No production rollout until all pass.

## Personal reports and period goals (2026-12-28)
- Separate `/insights/my-reports` saves named sales-report date presets, custom ranges, groupings, row views and existing drill filters. Other currently allowed templates can be saved as shortcuts; these are not arbitrary SQL or unrestricted joins. Storage is per-device, tenant/user/role scoped; no report results are persisted. Every reopen uses the current catalog and existing API checks. Source filters in a definition are not permission enforcement. Cross-device sync and configurable columns/metrics for all datasets are pending.
- The goal scorecards reuse confirmed company-wide net-sales goals for explicitly matching calendar-year and current-quarter windows; no overlap summing, unconfirmed target, invented budget, or gap on unavailable progress. Quarterly targets use their full quarter dates; actual is through today. Existing goal API access is unchanged; this is not a verified source authorization path.
- The release gate above applies to saved definitions, goal metadata/progress, all report previews, drilldowns and CSV exports. Source roles are still unverified: **NO-GO**. Do not deploy this UI candidate with the shared company credentials as a substitute for individual authorization.

### Distribution
My reports can copy/email a link to a sanitized template (no saved title, filters, tenant, credentials, or results). Recipient signs in under their own identity; links retain the period/group/view configuration only. CSV for sales reruns the existing report endpoint and verifies period, complete source and configured rep field before export, then applies saved filters; no new shared file store. Email opens the user's mail client for a link, not an attachment or automatic send. Secure attachment delivery, recipient-specific authorization, revocation, and non-sales export formats remain blocked by the provider security gate.

## Report Studio security vertical slice
`/api/report-studio` has its own strict live session and grant checks, no server cache, no provider write calls (normal OAuth refresh only), no raw sales facts delivered, row/column allowlists, and post-read/export grant checks. Uses QBO-only direct connection; denies QBD until source identity is proven. Evidence must be provisioned by an independent operator after real QuickBooks verification. `docs/REPORT_STUDIO_SCHEMA_REVIEW_ONLY.sql` is not an applied migration. No source grant creation API or owner bypass. Sales sources require verified single currency; no GL reconciliation is claimed. Sales, inventory quantity, customer name/state supported. Personal saved definitions scoped to authenticated tenant/user and validated against grants; shared links contain definition parameters only. CSV/XLSX are freshly authorized, not transferable privileges. Excel values intentionally preserved as strings for exact decimal representation.

Remaining P0: old `/api/insights`, `/api/dashboard`, other drilldown, cached summary and Lola paths are NOT governed by the new grant yet. Do not promote the draft or expose the old report surfaces as verified; route-by-route review and migration approval needed. Live provider permissions, manual grant verifier, revocation synchronization and end-to-end tests are still outstanding. File sharing, schedules, PDF, advanced goals, and further datasets are not yet implemented. No production changes.

## Verified overview and isolated acceptance containment
- `/api/report-studio/overview` aggregates MTD, QTD, YTD and monthly trend on verified source scope; prior sales/orders only if granted. Company-wide target metadata specifically requires `goal_target` and whole-company scope. Explicit calendar dates, matching currency, confirmed status and unique target required. No company targets combined with narrower customer actuals.
- `/insights/secure-overview` is a separate working candidate; legacy UI is still present until migrated. PDF is generated locally with escaped text, network/JS disabled, bounded 1,000 rows and post-render permission recheck. Browser rendering acceptance pending.
- `SECRETARYAI_REPORT_ONLY_ACCEPTANCE_ENABLED=true` is an opt-in **isolated staging sandbox** test mode, not a production feature switch. Exact API allowlist includes new report endpoints, basic boot/profile support and emergency automation pause. Legacy API calls (including old reports, dashboard, finance and Lola) return 403 without handler execution in that mode. Normal app mode unchanged; source-wide permission parity remains unproven and deployment NO-GO. No shared or production provisioning.


### Open-invoice aging candidate

Report Studio offers a separately granted `receivables` dataset for current positive-balance QBO invoices. The grant requires the existing financial permission, verified single-currency evidence, customer identity field, and allowed measures. Aggregate strictly within the permitted customer scope. Due-today is not overdue; unknown due date is separately represented as unaged. Unsupported precision, mixed explicit currency, duplicate scoped invoice identity, missing scoped customer labels, and future-dated invoices fail closed. This is not a ledger AR balance or payment reconciliation; unapplied credits and other receivables are excluded. No historical as-of query is offered. The UI and named exports distinguish this basis. QBD and normal app finance paths remain out of scope. The schema candidate remains review-only; no grant was provisioned or database changed.


### Open-bill aging candidate

`payables` requires a distinct verified QBO grant, financial role, two-decimal single-currency attestation, vendor field, and selected measures. A restricted grant uses `vendors` and exact QBO vendor IDs, never customer scope. A bounded GET-only bill query normalizes only valid header facts (no line descriptions, bill references or IDs sent to the browser). Scope precedes aggregation; post-read/export grant and active session checks remain. Missing due date is unaged, due today is not overdue. Invalid monetary facts, duplicate scoped IDs, inconsistent vendor labels, or explicit currency mismatches fail closed. Open unpaid bills are not the AP ledger; unapplied vendor credits and other payable entries are excluded. Not a payment scheduling or payment authorization feature. Review-only schema updated, not applied. QBD and legacy normal app finance paths still blocked from release.
