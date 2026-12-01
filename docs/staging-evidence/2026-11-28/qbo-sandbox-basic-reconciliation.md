# QBO sandbox — basic read-only reconciliation (2026-11-28)

Staging (Railway `SecretaryAI-Staging` / `staging`), deployed PR #152 code
(`b8553c9`, QBO refresh race fixes) at 2026-11-28 04:18 UTC with operator approval.
Company `89399925-…` (the only `staging_readonly_cron` company), `qb_type=online`,
`qb_connection_status=connected`, realm matches the operator's sandbox Company ID.

App side: `report_snapshots.dashboard_summary`, `generated_by=staging_readonly_cron`,
generated 2026-11-28 21:03 UTC, `source_read_status=completed`, `source_quality=partial`.
QuickBooks side: operator read the sandbox UI directly (screenshots: Customers & leads,
Sales & Get Paid overview, Invoice List and Profit and Loss for 2026-10-29..2026-11-28).

| Measure | QuickBooks sandbox | App snapshot | Result |
|---|---|---|---|
| Active customers | 29 | 29 (14 healthy, 5 slowing, 10 unknown) | MATCH |
| Invoices, 30-day window | 0 / $0.00 | `sales_30d` = 0 | MATCH (to the cent) |
| P&L Total Income, 30-day window (accrual) | $0 | `finance_comparison.status=unavailable` (`report_income_amount_missing`) | Fail-closed, not a mismatch: an empty Income section is not asserted as $0 |

Reference for the pending full AR gate (PR #208 AR preview is NOT deployed to staging):
QuickBooks shows 20 open invoices, all overdue, $5,282 open; $750 unbilled; $0 recently paid.
That gate must reproduce these counts and cents.

Not covered: per-invoice/payment AR reconciliation, AP, writes of any kind (none performed).
