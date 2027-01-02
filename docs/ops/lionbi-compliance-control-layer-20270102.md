# Lion BI compliance control layer / release gate
January 2, 2027

This is a staged implementation, not a regulator certification or automatic filing system.

## Scope
- PR #388: strict compliance API list contracts, source-failure indicators, nonblocking setup.
- Market Access: single case workflow in existing filing packets, 50 states and DC; six proposed program types. A program is a research selection, not a determination. Curated agency links and the TTB nationwide agency directory are research starting points only; each application requires exact official-source confirmation. A downloadable preparation brief is explicitly not an agency form.
- Draft → review with documented scope and checklist → owner/manager sign-off → actual agency reference → recorded acceptance with authorization evidence, effective date and expiry or no-expiry attestation. Rejection/void and return to draft are controlled. Existing generic packet status cannot bypass the workflow.
- Tenant derived from auth; deterministic request UUID per tenant; status compare-and-set; transactional append-only history; migration readiness check before writes.
- Recorded authorization expiry and 90-day internal renewal reminder appear in the existing compliance calendar (not a statutory deadline).
- Catalog reconciliation is read-only; exact normalized, unambiguous SKU matching; missing, duplicated and unmatched records are not approval. No auto-classification or automatic license creation.
- Shipment single/batch: same SKU resolution, auditable advisory checks; missing evidence does not authorize release. Audit failure returns unavailable. Approval of a Sales Desk order rechecks current inputs and holds if evidence changes. This gate does not create a shipping entitlement or replace the required regulatory review.

- Control Center overview shows live product gaps, curated rules to confirm and market-access action counts independently; source failures display unavailable rather than zero. Lola's owner/manager compliance context uses the same bounded case summary on interstate questions, with no right-to-sell assertions.

## Pre-release verification
1. Run full CI including component, API, SQL and migration checks. Apply migration only in isolated staging first; verify roles and explicit service-role-only RPC, trigger rollback on rejected event, concurrent transition and tenant isolation.
2. Seed real authorized test records and exercise NY→MA/NC and an uncurated state. Verify the official agency program, applicability, fees, deadlines, forms and renewal requirements for the exact company/activity with qualified reviewer. Do not rely on seed/source links alone.
3. Verify the UI on desktop/mobile keyboard navigation, screen reader, error recovery, approvals and idempotent retry. Verify source failures and 0/81 mismatch in the test company.
4. Check order approval against expired or withdrawn customer/brand records, price and stock changes; verify field-order handoff, fulfillment date and final dispatch. Test real QuickBooks sandbox and audit retention. Do not auto-enable additional states.
5. Establish verified 50-state, product/activity-specific evidence coverage, legal review and versioned monitoring before offering legal conclusions. Integration with final dispatch, pricing/trade promotion hard controls, recall quarantine, Lola proactive cross-workspace exception routing, and jurisdiction-specific direct e-filing adapters remains a follow-on release. Never fabricate agency submissions.
6. Production deployment only after migrations, staging/UAT and release gates are confirmed; production is auto-deploy on default and concurrent staging work must not be overwritten.

## Operational limitations
The program type list and 90-day renewal window are product defaults, not state law. This tracks application preparation, external submission and evidence; it does not send or sign agency forms. The authorization is not automatically added to a sales license or used to approve orders. The legacy rules engine covers only part of the legal landscape. A passed check is advisory, and the recorded application needs separately verified scope before operational reliance.
