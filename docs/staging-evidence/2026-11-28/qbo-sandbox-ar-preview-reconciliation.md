# QBO sandbox — full read-only AR preview reconciliation (2026-11-29)

Staging (Railway `SecretaryAI-Staging` / `staging`), operator-approved deploys of
branch `claude/staging-qbo-ar-preview-20261128`:
#152 (QBO refresh race fixes) + #208 (AR payment preview) + #221 (aggregate
count guards) + owner-only "Run receivables check" card + stage logging +
QBO credit memo support (`6ecc212`). `SECRETARYAI_AR_PAYMENT_PREVIEW_ENABLED=true`
on the staging backend only. No database migrations. No QuickBooks writes.

## Run history
1. First run: 503. Logging added (stage + exception class; message only for
   fixed internal error types). Second run logged
   `provider_read_or_comparison (QBOARSourceInvalid: QBO payment adjustment unsupported)`:
   the sandbox has a payment line linked to a CreditMemo, which #208 refused.
2. Credit memo support added: credit lines are non-cash
   (cash = invoice lines − credit lines + unapplied), credit memos are read and
   COUNTed in both passes, and each credit must match an existing memo with the
   same tenant, customer and currency, and never exceed total − remaining credit.
3. Third run (2026-11-29): `aligned_not_certified`.

## Result vs QuickBooks (operator read the sandbox UI)

| Measure | QuickBooks sandbox | AR preview | Result |
|---|---|---|---|
| Invoices, all statuses and dates | 31 | 31 | MATCH |
| Open invoices | 20 (Customers & leads: "20 open invoices") | 31 − (14 linked − 3 partial) = 20 | MATCH (derived) |
| Invoices whose settled amount ≠ linked cash + credit (cents) | — | 0 | Aligned |
| Unapplied payments | — | 0 | — |
| Credit memos | not yet counted by operator | 1 | Pending operator confirmation |

Status is `aligned_not_certified`: a non-certified, read-only comparison of two
stable bounded provider reads, not an accounting reconciliation or audit.
