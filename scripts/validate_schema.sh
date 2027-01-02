#!/usr/bin/env bash
# Validate that the database schema files apply cleanly, catching DDL drift or
# errors before they reach Supabase. Requires psql + a reachable Postgres via the
# standard PG* env vars (PGHOST/PGPORT/PGUSER/PGPASSWORD/PGDATABASE).
set -euo pipefail
cd "$(dirname "$0")/.."

echo '── checking migration SQL source parity (read-only)'
python3 scripts/check_migration_source_parity.py
python3 scripts/check_staging_migration_bundle.py
python3 scripts/check_function_search_paths.py
echo '✓ V1–V16 manual and Supabase migration copies match; function definitions audited.'

# Supabase provides auth.jwt(), used by the RLS policies; shim it so the schema
# applies on a plain Postgres in CI.
psql -v ON_ERROR_STOP=1 -c \
  "CREATE SCHEMA IF NOT EXISTS auth; CREATE OR REPLACE FUNCTION auth.jwt() RETURNS jsonb AS \$\$ SELECT coalesce(nullif(current_setting('request.jwt.claims', true), '')::jsonb, '{}'::jsonb) \$\$ LANGUAGE sql STABLE;"

# Supabase predefines API roles. CI's vanilla PostgreSQL doesn't; emulate
# them only in this disposable validation database, without production secrets.
psql -v ON_ERROR_STOP=1 <<'SQL'
DO $roles$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='anon') THEN
        CREATE ROLE anon NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='authenticated') THEN
        CREATE ROLE authenticated NOLOGIN;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='service_role') THEN
        CREATE ROLE service_role NOLOGIN BYPASSRLS;
    END IF;
END
$roles$;
GRANT USAGE ON SCHEMA auth TO authenticated, anon, service_role;
SQL

for f in database/schema.sql database/schema_v2_additions.sql database/schema_v3_integrations.sql supabase/migrations/20250322000000_draft_expiry.sql supabase/migrations/20250322000001_ingested_files_hash.sql supabase/migrations/20250325000000_report_snapshots.sql supabase/migrations/20250325000001_memory.sql supabase/migrations/20250325000002_feed_events.sql supabase/migrations/20250325000003_workflows.sql supabase/migrations/20250325000004_connector_fields.sql supabase/migrations/20250325000005_conductor_end_user.sql database/schema_v4_connector_secret_digest.sql database/schema_v5_stock_ledger.sql database/schema_v6_purchasing_receiving.sql database/schema_v7_purchasing_evidence.sql database/schema_v8_evidence_integrity.sql database/schema_v9_malware_review.sql database/schema_v10_agent_execution_ledger.sql database/schema_v11_atomic_agent_execution_claims.sql database/schema_v12_dedicated_execution_role.sql database/schema_v13_atomic_durable_draft_approval.sql database/schema_v14_immutable_approved_email_payload.sql database/schema_v15_staging_email_allowlist_claim.sql database/schema_v16_trigger_function_search_paths.sql; do
  echo "── applying $f"
  psql -v ON_ERROR_STOP=1 -f "$f"
done
# Apply the additional function-bearing finance migration on the scratch DB
# before auditing all functions defined by supabase/migrations.
psql -v ON_ERROR_STOP=1 -f supabase/migrations/20261108034956_provisional_purchasing_cost_assessments.sql
# Only the new additive migration follows the legacy V1–V16 mirrored baseline.
psql -v ON_ERROR_STOP=1 -f supabase/migrations/20261115030500_lock_trigger_function_search_path.sql
echo "✓ All schema files applied cleanly."
echo '── testing legacy core RLS and no unsafe client grants'
psql -v ON_ERROR_STOP=1 -f scripts/test_legacy_core_security.sql
echo '✓ Legacy module security checks passed.'

echo '── validating legacy billing/compliance migrations in disposable PostgreSQL'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20250325000001_billing.sql
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261030013756_stripe_billing_safety.sql
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261102224323_billing_checkout_historical_invoice_safety.sql
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20250325000003_compliance.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_legacy_billing_compliance_security.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_stripe_billing_safety.sql
echo '✓ Billing and compliance schema RLS checks passed.'

echo '── validating internal browser, ingestion and computer-use queues'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20250331000009_phase6_ingestion.sql
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20250331000010_phase7_cu.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_legacy_internal_queues.sql
echo '✓ Internal queues RLS and tenant FK checks passed.'

echo '── validating Phase1 connector/automation control-plane schemas'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20250328000007_phase1_schema.sql
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20250331000008_phase4_capability_routes.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_phase1_control_plane_security.sql
echo '✓ Phase1/Phase4 control-plane access checks passed.'

echo '── validating Phase 1 compliance atomic record/audit transaction'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261115000000_compliance_atomic_policy_audit.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_compliance_atomic_policy_audit.sql
echo '✓ Compliance atomic record/audit and cross-tenant rollback checks passed.'

echo '── validating candidate price-posting rulebook and tenant human-review safeguards'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261115010000_compliance_price_posting_rulebook.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_compliance_price_posting_rulebook.sql
echo '✓ Regulatory candidate rules, per-tenant human review, and immutability checks passed.'

echo '── validating owner-authorized, audited human rule attestation'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261115020000_price_posting_human_attestation.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_price_posting_human_attestation.sql
echo '✓ Review authorization, tenant isolation and atomic audit rollback passed.'

echo '── validating internal price preparation and unverified reference ledger'
psql -v ON_ERROR_STOP=1 -f supabase/migrations/20261114162323_pricing_pricebook_cost_basis_staging_20261114.sql
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261115030000_price_posting_preparation_ledger.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_price_posting_preparation_ledger.sql
echo '✓ Internal case source tenant isolation, immutability, audit rollback and unverified receipt checks passed.'

echo '── validating exact-capability tenant policy scope on regulated audit transactions'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261115040000_price_posting_specific_policy_guard.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_price_posting_specific_policy_guard.sql
echo '✓ Generic allow, wrong path, cross-tenant policy and revoked rules fail atomic regulated audit.'

echo '── validating append-only unverified accounting price observation sources'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261115050000_price_posting_accounting_observations.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_price_posting_accounting_observations.sql
echo '✓ Accounting evidence ownership, unit basis, immutable history and read-only grants passed.'

echo '── validating owner-only read-mode QB candidate item identity bindings'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261115060000_price_posting_capture_bindings.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_price_posting_capture_bindings.sql
echo '✓ Unverified QB candidate identities, tenant scope and immutable read-only grants passed.'

echo '── diagnostic-only check of incompatible blanket DELETE guard proposal'
psql -v ON_ERROR_STOP=1 -f scripts/test_logistics_delete_guard_proposal.sql
echo '✓ Synthetic blanket-guard fixture checked only; NOT a migration release candidate.'

echo '── validating erasure-safe additive Logistics privilege migration in disposable PostgreSQL'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261109000011_logistics_journey.sql
# Reproduce the effective Supabase staging grant before the hardening candidate.
psql -v ON_ERROR_STOP=1 -c "GRANT SELECT, INSERT, DELETE ON TABLE public.logistics_events TO service_role"
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261114230000_logistics_events_service_delete_revoke.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_logistics_events_delete_privileges.sql
echo '✓ Direct service-role DELETE denied; append/read preserved; company erasure cascade preserved.'
echo '── detecting service-role company-delete cascade bypass in disposable PostgreSQL'
psql -v ON_ERROR_STOP=1 -f scripts/test_logistics_parent_cascade_bypass.sql
echo '::warning::Logistics release NO-GO: service-role parent company deletion can still erase the ledger by FK cascade.'
echo '── testing REVIEW-ONLY parent DELETE revocation mitigation in disposable PostgreSQL'
psql -v ON_ERROR_STOP=1 -f scripts/test_company_delete_revoke_proposal.sql
echo '::warning::Parent grant-only mitigation is NOT deployable until service-role registration cleanup and lawful-erasure workflow are refactored.'
echo '── issue #206: company FK RESTRICT keeps logistics history (rolled back in disposable PostgreSQL)'
psql -v ON_ERROR_STOP=1 -f scripts/test_logistics_company_delete_restrict.sql
echo '✓ A company with logistics history cannot be hard-deleted by service_role or owner; no-history deletion and explicit erasure still work.'
echo '── lot ledger, SKU supply profiles and vessel tracking tables (rolled back in disposable PostgreSQL)'
psql -v ON_ERROR_STOP=1 -f scripts/test_import_inventory_traceability.sql
echo '✓ Server-only, tenant-policied, append-only lot ledger with RESTRICT company FK.'






echo '── checking procurement and private morning briefing extensions'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20250327000005_procurement_cycles.sql
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20250327000006_qbo_token_expiry.sql
psql -v ON_ERROR_STOP=1 -f supabase/migrations/20261024053100_private_morning_briefings.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_procurement_briefing_schema.sql
echo '✓ Procurement, QBO expiry and briefing checks passed.'

echo '── validating staff roles and team workspace (tasks, onboarding, knowledge, office)'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261221110000_department_staff_roles.sql
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261221110100_team_workspace.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_team_workspace.sql
echo '✓ Team workspace tenant isolation, same-company people and grants passed.'




echo "── running real PostgreSQL stock-ledger integrity tests"
psql -v ON_ERROR_STOP=1 -f scripts/test_stock_ledger.sql
echo "✓ Stock-ledger integrity checks passed."

echo '── testing approved purchase-to-stock lifecycle'
psql -v ON_ERROR_STOP=1 -f scripts/test_purchasing_receiving.sql
echo '✓ Purchase-to-stock acceptance tests passed.'

echo '── testing unverified purchasing evidence and cost claims'
psql -v ON_ERROR_STOP=1 -f scripts/test_purchasing_evidence.sql
echo '✓ Purchasing evidence isolation and immutability checks passed.'

echo '── testing V8 document byte-integrity attestations'
psql -v ON_ERROR_STOP=1 -f scripts/test_evidence_integrity.sql
echo '✓ Evidence integrity attestation checks passed.'

echo '── testing V9 antivirus attestations and independent review'
psql -v ON_ERROR_STOP=1 -f scripts/test_evidence_malware_review.sql
echo '✓ Malware scan and independent review acceptance passed.'

echo '── testing V10 dormant execution ledger isolation and state guards'
psql -v ON_ERROR_STOP=1 -f scripts/test_agent_execution_ledger.sql
echo '✓ Execution ledger checks passed.'

echo '── testing V11 atomic claim and fencing contract'
psql -v ON_ERROR_STOP=1 -f scripts/test_atomic_agent_execution_claims.sql
echo '✓ Atomic claim checks passed.'

echo '── testing V12 least-privilege database execution role'
psql -v ON_ERROR_STOP=1 -f scripts/test_execution_role.sql
echo '✓ Execution role privilege checks passed.'

echo '── testing atomic durable approval and tenant authorization'
psql -v ON_ERROR_STOP=1 -f scripts/test_durable_approval.sql
echo '✓ Atomic approval checks passed.'

echo '── testing V15 immutable approved email payload and claim'
psql -v ON_ERROR_STOP=1 -f scripts/test_approved_email_snapshot.sql
echo '✓ Immutable email snapshot checks passed.'

echo '── testing V17 staging email recipient allowlist'
psql -v ON_ERROR_STOP=1 -f scripts/test_staging_email_allowlist.sql
echo '✓ Staging email allowlist checks passed.'

echo '── asserting trigger search paths are pinned'
psql -v ON_ERROR_STOP=1 -Atc "SELECT CASE WHEN count(*) = 3 AND bool_and('search_path=pg_catalog, public, pg_temp' = ANY(coalesce(p.proconfig, ARRAY[]::text[]))) THEN 'ok' ELSE 'bad' END FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname = 'public' AND p.proname IN ('update_updated_at','reject_stock_movement_rewrite','reject_purchase_evidence_rewrite')" | grep -qx ok
echo '✓ Trigger search paths are pinned.'
echo '── checking every migration-defined function against disposable pg_proc'
python3 scripts/check_function_search_paths.py --sql > /tmp/secretaryai-function-search-path-check.sql
psql -v ON_ERROR_STOP=1 -At -f /tmp/secretaryai-function-search-path-check.sql | grep -qx ok
echo '✓ All migration-defined functions have a safe runtime search_path.'

echo '── validating product brand overrides (sales report)'
psql -v ON_ERROR_STOP=1 -f supabase/migrations/20261129130000_product_brand_overrides.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_product_brand_overrides.sql
echo '✓ Product brand overrides are server-only, tenant-keyed and non-deletable.'

echo '── validating owner goals, watch items and research findings'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261221020000_owner_goals_watch_research.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_owner_goals_watch_research.sql
echo '✓ Goals, watch items and findings are server-only, tenant-keyed and non-deletable.'

echo '── validating Sales Desk order queue and order channel (applied twice: must be re-runnable)'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261221080000_sales_ops.sql
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261222170000_sales_order_channel.sql
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261222170000_sales_order_channel.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_sales_order_channel.sql
echo '✓ Order channel is nullable, CHECK-limited, additive and still tenant-isolated.'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261230100000_order_entry.sql
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261230100000_order_entry.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_order_entry.sql
echo '✓ Order entry starts off, needs a QuickBooks number to say entered, and is server-only.'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261230230000_field_sales.sql
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261230230000_field_sales.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_field_sales.sql
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20270102010000_field_day_plan.sql
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20270102010000_field_day_plan.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_field_sales.sql
echo '✓ Field sales is server-only; a saved visit cannot be changed or added twice.'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261231210000_report_studio.sql
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261231210000_report_studio.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_report_studio.sql
echo '✓ Report Studio access starts empty, keeps profit from sales reps, and is server-only.'

echo '── validating the saved copy of QuickBooks sales'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20270103010000_sales_copy.sql
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20270103010000_sales_copy.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_sales_copy.sql
echo '✓ The sales copy is server-only, belongs to one QuickBooks company and is erased on disconnect.'

echo '── validating compliance department rulebook, drafts, packets, journey and recalls'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261221090000_compliance_department.sql
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261221090100_compliance_rulebook_seed.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_compliance_department.sql
echo '── validating interstate market access transaction and audit guard'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20270102090000_compliance_market_access.sql
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20270102090000_compliance_market_access.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_compliance_market_access.sql
echo '✓ Market access migration replay, role constraints and atomic audit rollback verified.'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261221071000_import_inventory_traceability.sql
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20270102100000_compliance_operational_controls.sql
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20270102100000_compliance_operational_controls.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_compliance_operational_controls.sql
echo '✓ Unverified seeds, verified-evidence rules, tenant isolation and append-only history passed.'

echo '── validating supplier bill backs (arrangements, claims, settlements)'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261221140000_brand_portfolio_intelligence.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_brand_portfolio_intelligence.sql
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261224110000_supplier_bill_backs.sql
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261228160000_lola_assignments.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_supplier_bill_backs.sql
echo '✓ Claim money, status, tenant isolation and grants passed.'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261231100000_bill_back_requests.sql
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261231100000_bill_back_requests.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_bill_back_requests.sql
echo '✓ Bill back requests start off, stay in one company, bill a supplier once and keep amounts fixed.'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261231220000_supplier_orders.sql
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261231220000_supplier_orders.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_supplier_orders.sql
echo '✓ Supplier orders start off, are saved once and cannot count as sent without a purchase order.'

echo '── validating email triage, attachment extraction and follow-up tables'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261221100000_email_communications.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_email_communications.sql
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261228140000_mail_center.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_mail_center.sql
echo '✓ Email communication tables are server-only, tenant-scoped and non-truncatable.'

echo '── verifying V1–V5 installed baseline without history mutation'
psql -v ON_ERROR_STOP=1 -f scripts/verify_staging_schema_baseline.sql
echo '✓ V1–V5 baseline verified.'

echo '── validating automation kill switch and tamper-evident action_log (safety workstream)'
# Emulate Supabase's default broad table grants so the REVOKEs are really tested.
psql -v ON_ERROR_STOP=1 -c "GRANT ALL ON TABLE public.action_log TO anon, authenticated, service_role"
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261221120000_automation_kill_switch.sql
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261221120100_tamper_evident_action_log.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_tamper_evident_action_log.sql
echo '✓ Kill-switch state is server-written; action_log is hash-chained, append-only and verifiable.'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261221120200_outbound_recipient_allowlist.sql
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261221120300_feature_builder_recipes.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_safety_trust_tables.sql
echo '✓ Outbound allowlist and feature-builder recipes are tenant-scoped, server-written and trust-gated.'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261221120400_atomic_kill_switch_change.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_atomic_kill_switch_change.sql
echo '✓ Kill-switch state changes and their audit rows commit atomically.'

echo '── validating pricing autopilot (product cards, rate changes, price approval, published checks)'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261224100000_pricing_autopilot.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_pricing_autopilot.sql
echo '✓ Two-person price approval, history, tenant isolation and grants passed.'

echo '── validating AI cost tracking and spending limits'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261224120000_ai_usage.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_ai_usage.sql
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261228100000_google_meet_connections.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_google_meet_connections.sql
echo '✓ AI costs add up per company and month, are server-only and cannot be rewritten.'

# Applied last: it reads automation_controls (20261221120000) at run time.
echo '── applying approved-draft email delivery (20261222200000) and re-checking ledger guards'
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261222200000_approved_draft_email_delivery.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_agent_execution_ledger.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_execution_role.sql
echo '✓ Delivery migration applied; uncertain sends still cannot be requeued.'

# Last on purpose: it covers every table above. Emulate Supabase's automatic
# grants first, so the revokes are really tested.
echo '── validating that browser database roles cannot change data'
psql -v ON_ERROR_STOP=1 <<'SQL'
GRANT ALL ON TABLE public.users, public.drafts, public.follow_up_notes, public.conversations TO anon, authenticated, service_role;
ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ALL ON TABLES TO anon, authenticated, service_role;
SQL
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261231200000_browser_roles_read_only.sql
psql -v ON_ERROR_STOP=1 -f backend/supabase/migrations/20261231200000_browser_roles_read_only.sql
psql -v ON_ERROR_STOP=1 -f scripts/test_browser_roles_read_only.sql
echo '✓ Browser roles are read-only at most, new tables included; the API role is unchanged.'
