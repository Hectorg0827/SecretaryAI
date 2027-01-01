# Saved copy of QuickBooks sales

Sales pages wait for QuickBooks on most visits. Lion BI will keep its own copy of
the sales documents and update it every 15 minutes. QuickBooks stays the official
record and is never written to. QuickBooks Online only.

## Steps, each released and approved on its own

1. Empty tables, company separation and the erase rule. **Done: live since 2027-01-01.**
2. Download 25 months, once, for one company. No page uses it. **Built, switched off.**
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
  The unit price is not saved either: the last price a customer paid (Field sales) and
  the pricing checks keep reading QuickBooks, or use amount divided by quantity.
- `lines` is `[{"error": "unreadable"}]` when QuickBooks' own lines could not be read. The
  total is right; a report by product must refuse that period, as the live one does.
- Permission checks and the rep's assigned-customer filter run before any read.

## The first download (step 2)

`app/sales_copy.py`, run by `tasks.sales_copy.fill_all` at 07:20 UTC each night.

- **Off until `SALES_COPY_COMPANY_IDS` names a company id** on the worker. It then runs
  once for that company; a failed night erases what it saved and tries again the next.
- Reads one month and one record type at a time, straight from QuickBooks: about 126
  reads, plus one for every further 1,000 records in a month. Waits a minute, up to
  three times, when QuickBooks is busy.
- `read_at` is the start of the download less five minutes, so step 3 must first ask
  QuickBooks for every change since then. Until it has, the copy can miss edits made
  while it was downloading, and no page may use it.
- At the end it counts the saved rows; if any are missing nothing is kept.
- To stop: clear the setting. That does not erase a finished copy; see Erasing.

## Erasing

Every row hangs from the company's `sales_copy` row for one QuickBooks company.
A trigger on `companies` deletes that row when the QuickBooks company is removed or
changed, in the same transaction as the disconnect. A download still running then
has nothing to attach to and fails. To erase by hand, delete the `sales_copy` row.
Database backups keep erased rows until the backups expire.
