# Saved copy of QuickBooks sales

Sales pages wait for QuickBooks on most visits. Lion BI will keep its own copy of
the sales documents and update it every 15 minutes. QuickBooks stays the official
record and is never written to. QuickBooks Online only.

## Steps, each released and approved on its own

1. Empty tables, company separation and the erase rule. **This file's migration.**
2. Download 25 months, once, for one company. No page uses it.
3. Update every 15 minutes; compare totals every night.
4. Compare old and new answers in the background for 7 days. They must match to the cent.
5. My Numbers, sales reports, goals and the rep's first page read the copy.
6. Money owed and the customer pages read the copy.

Before step 2: confirm the Intuit partner tier and its monthly read limit.
Before other companies: the owner and a lawyer settle the privacy policy wording.

## Rules the next steps must keep

- `covers_from` stays NULL until the whole first download is in. A page may use the
  copy only when it is set and covers the dates asked for; otherwise it reads
  QuickBooks. An incomplete copy is never shown as a smaller number.
- Every page shows `read_at`. A failed update keeps the old time and says so.
- Unpaid invoices are kept however old they are, because money owed needs them. All
  other documents and payments older than 25 months are deleted monthly.
- Documents deleted in QuickBooks are deleted here. Voided ones keep their status.
- `lines` holds `item_id`, `name`, `quantity`, `amount`. Free text is not saved.
- Permission checks and the rep's assigned-customer filter run before any read.

## Erasing

Every row hangs from the company's `sales_copy` row for one QuickBooks company.
A trigger on `companies` deletes that row when the QuickBooks company is removed or
changed, in the same transaction as the disconnect. A download still running then
has nothing to attach to and fails. To erase by hand, delete the `sales_copy` row.
Database backups keep erased rows until the backups expire.
