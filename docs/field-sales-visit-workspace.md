# Lion BI field-sales visit workspace

## Workflow
- Sales Desk → Field sales → Customers → assigned account.
- Count bottles/cans/individual units by shelf, backroom and display/cooler. Blank is unknown; zero is an observation. Configured case packs provide a quick +1 case count shortcut.
- Save the inventory-only visit even if no order is taken. Old visit rows are preserved. The saved UUID is reused on retry.
- Select exact active catalog item IDs and request cases. Review the actual account-specific price used by existing order matching. Order submission creates a needs-review request; no QuickBooks write, invoice, stock reservation or fulfillment is implied.
- The full quantity remains requested even if distributor on-hand is zero or unknown. Store an on-hand snapshot and potential shortage in the order's existing JSON, expose warnings to reps and Sales Desk. This is not a live allocation/backorder fulfillment ledger.
- Selected-product inspector has a thumbnail and expandable presentation dialog. Owner can configure package, units per case and approved local product image path from a customer's usual products. Actual product photos must be supplied and published through the existing asset pipeline.

## Movement evidence
A complete count needs all three zones (explicit 0 for absent zones). A comparable interval needs an attested receipt total, net non-sale adjustment, and an exact preceding count ID; negative calculated movement, gaps or unverified changes cannot be used. At least two consecutive valid intervals are needed. Weighted weekly estimate uses up to four latest valid intervals. A count with no purchase is equally valuable. Legacy undifferentiated counts are excluded. The last 60 visits are considered; no consumer POS sales claim is made.

Suggested case quantities require complete current count, verified movement, configured units per case, explicit confirmed inbound units and a selectable coverage assumption (14 days default). Suggestions do not reserve stock, and the rep can override quantities. Until individual-unit pricing and sale policies are validated, structured orders use full cases, consistent with existing estimate matching. No automatic receipt inference from invoice quantities.

## Release
Existing visit and order JSON fields are reused. An additive migration adds the routing preferences to order_entry_settings. Validate exact-head CI, role-scoped test accounts, verified distributor on-hand units, retry/idempotency, product image assets, and real delivery evidence. Automated per-line allocation, allocation release/fulfillment notification, receipt ingestion, offline sync and individual-unit ordering are follow-up work requiring reliable source contracts. Do not enable production writes based on these UI tests.


## Routing settings
Only a user with existing order-entry settings/approval permission can select review queue (default), Email (one validated address), or QuickBooks estimate. The route and configured destination are frozen on the original field order, not chosen by reps. Email queues one deterministic pending approval using the existing durable approved-email pipeline; it never sends inline and requires mailbox, recipient approval, policy and outbound safeguards. Sales Desk can retry preparation without duplicate drafts. Email-routed orders cannot be entered through the QuickBooks entry action. QuickBooks mode retains server and company write switches, authorized human review, supported QuickBooks Online connector, and estimate idempotency controls. Existing order-entry controls are unchanged for older orders. No destination selected or enabled in production.
