/// <reference types="vite/client" />
import { complianceList } from './complianceContracts';
import { clearDeviceCopy } from './deviceCopy';
import type { LolaContext } from './lolaContext';
import { tl } from './i18n';
import { useAccountNoticeStore } from '../stores/accountNoticeStore';
/**
 * API client for the Lion BI backend.
 * All requests are authenticated via JWT Bearer token.
 */

// Both Vite dev and the deployed web server proxy these same-origin routes.
const API_BASE = (import.meta.env.VITE_API_URL ?? '').replace(/\/$/, '');

function getToken(): string | null {
  return localStorage.getItem('secretary_token');
}

let _refreshing: Promise<string | null> | null = null;

async function _tryRefresh(): Promise<string | null> {
  const token = getToken();
  if (!token) return null;
  try {
    const res = await fetch(`${API_BASE}/auth/refresh`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ access_token: token }),
    });
    if (!res.ok) return null;
    const data = await res.json();
    if (data.access_token) {
      localStorage.setItem('secretary_token', data.access_token);
      return data.access_token;
    }
  } catch {
    // network error — fall through
  }
  return null;
}

const LOGOUT_TIMEOUT_MS = 5000;

/**
 * End the current session on the server, so a copy of its token stops working.
 *
 * An expired token can still be renewed for a while, and the server only
 * revokes a live one, so on a 401 it is renewed once and the new token revoked.
 * Nothing is written to storage here. Resolves false when the server did not
 * confirm; the caller still clears this device either way.
 */
async function endServerSession(): Promise<boolean> {
  const token = getToken();
  if (!token) return true;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), LOGOUT_TIMEOUT_MS);
  const revoke = (bearer: string) => fetch(`${API_BASE}/auth/logout`, {
    ...requestInit('POST', bearer), keepalive: true, signal: controller.signal,
  });
  try {
    const first = await revoke(token);
    if (first.status !== 401) return first.ok;
    const renewed = await fetch(`${API_BASE}/auth/refresh`, {
      ...requestInit('POST', null, { access_token: token }), keepalive: true, signal: controller.signal,
    });
    // The server refuses to renew it: the session is already over.
    if (renewed.status === 401) return true;
    if (!renewed.ok) return false;
    const { access_token: fresh } = await renewed.json();
    return Boolean(fresh) && (await revoke(fresh)).ok;
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
  }
}

async function responseError(response: Response): Promise<Error> {
  const payload = await response.json().catch(() => null);
  const detail = payload?.detail;
  if (response.status === 402) useAccountNoticeStore.getState().report('subscriptionEnded');
  if (payload?.error === 'qbo_reconnect_required') {
    useAccountNoticeStore.getState().report('quickBooksExpired');
    return Object.assign(new Error(tl('QuickBooks needs to be reconnected in Settings.', 'Hay que reconectar QuickBooks en Configuración.')),
      { code: 'qbo_reconnect_required', status: response.status });
  }
  if (typeof detail === 'string') return Object.assign(new Error(detail), { status: response.status });
  if (detail && typeof detail === 'object' && !Array.isArray(detail)
      && typeof (detail as { message?: unknown }).message === 'string') {
    // Structured refusals such as plan_upgrade_required keep their fields so
    // the UI can show an upgrade prompt instead of a bare error.
    const error = new Error((detail as { message: string }).message) as Error & {
      code?: string; detail?: Record<string, unknown>; status?: number;
    };
    error.code = typeof (detail as { code?: unknown }).code === 'string' ? (detail as { code: string }).code : undefined;
    error.detail = detail as Record<string, unknown>;
    error.status = response.status;
    return error;
  }
  if (Array.isArray(detail)) {
    const messages = detail.map((item: { msg?: unknown }) => item.msg)
      .filter((message: unknown): message is string => typeof message === 'string');
    if (messages.length) return new Error(messages.join('; '));
  }
  return new Error(`Request failed (HTTP ${response.status}). Please try again.`);
}

/**
 * Fetch options for one attempt. A FormData body is sent as-is with no
 * Content-Type header, so the browser adds the multipart boundary itself.
 */
function requestInit(method: string, token: string | null, body?: unknown): RequestInit {
  const isForm = typeof FormData !== 'undefined' && body instanceof FormData;
  return {
    method,
    headers: {
      ...(isForm ? {} : { 'Content-Type': 'application/json' }),
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: isForm ? body : body ? JSON.stringify(body) : undefined,
  };
}

async function request<T>(method: string, path: string, body?: unknown,
  read: (response: Response) => Promise<unknown> = (r) => r.json()): Promise<T> {
  const token = getToken();
  const response = await fetch(`${API_BASE}${path}`, requestInit(method, token, body));

  if (response.status === 401 && path !== '/auth/login' && path !== '/auth/register') {
    // Attempt a silent token refresh once
    if (!_refreshing) {
      _refreshing = _tryRefresh().finally(() => { _refreshing = null; });
    }
    const newToken = await _refreshing;
    if (newToken) {
      // Retry the original request with the new token
      const retry = await fetch(`${API_BASE}${path}`, requestInit(method, newToken, body));
      if (retry.ok) return retry.status === 204 ? undefined as T : (await read(retry)) as T;
      // A valid refreshed session can still lack permissions or a subscription.
      if (retry.status !== 401) throw await responseError(retry);
    }
    // Refresh failed — redirect to login
    localStorage.removeItem('secretary_token');
        clearDeviceCopy();
    localStorage.removeItem('secretary_company_id');
    localStorage.removeItem('secretary_role');
    window.location.href = '/login';
    throw new Error('Session expired');
  }

  if (!response.ok) {
    throw await responseError(response);
  }

  return response.status === 204 ? undefined as T : (await read(response)) as T;
}

// ─── Types ────────────────────────────────────────────────────────────────────

export interface FeedEvent {
  id: string;
  event_type: string;
  title: string;
  body: string;
  priority: 'high' | 'medium' | 'low';
  action_label: string | null;
  action_type: string | null;
  action_data: Record<string, unknown>;
  entity_name: string | null;
  is_read: boolean;
  created_at: string;
  /** Lola's 3-line finding with source links (added by the server). */
  finding?: import('./alertActions').Finding;
}

export interface DashboardSummary {
  accounts: { healthy: number; slowing: number; at_risk: number; dormant: number; unknown: number } | null;
  inventory_alerts: InventoryAlert[];
  /** Products with stock on hand but no verified sell rate; null means coverage is unknown or access is masked. */
  inventory_unassessed: number | null;
  /** Products QuickBooks shows below zero; null when unknown or masked. */
  inventory_count_errors?: number | null;
  pending_actions: number | null;
  unread_emails: number | null;
  /** True when there may be more: counting stops at this number. */
  unread_emails_capped?: boolean;
  /** ISO timestamp of when the QB-derived data was last computed by the scheduler */
  generated_at: string | null;
  /** true when data came from the shared snapshot cache (not recomputed live) */
  cached: boolean;
  /** Backend freshness check; null means the field was missing or untrusted. */
  snapshot_stale: boolean | null;
}

export type BriefingSectionV1 = 'red_alerts' | 'yellow_alerts' | 'opportunities'
  | 'scoreboard' | 'todays_priorities' | 'actions_taken';

export interface BriefingEvidenceV1 {
  source_system: string;
  source_record_id: string;
  fetched_at: string;
  quality: 'verified' | 'partial' | 'unavailable';
  confidence: number;
}

export interface BriefingEntryV1 {
  entry_id: string;
  section: BriefingSectionV1;
  title: string;
  status: 'open' | 'resolved' | 'needs_review' | 'source_unavailable';
  detected_at: string;
  proposed_action_id: string | null;
  evidence: BriefingEvidenceV1[];
}

export interface BriefingTodayResponseV1 {
  contract_version: '1.0';
  company_id: string;
  audience_role: 'owner' | 'manager';
  created_at: string;
  sections: Record<BriefingSectionV1, BriefingEntryV1[]>;
  source_coverage: 'dashboard_snapshot_only' | 'dashboard_snapshot_plus_purchasing'
    | 'dashboard_snapshot_plus_finance_docs'
    | 'dashboard_snapshot_plus_purchasing_and_finance_docs';
  complete_digest: false;
  source_quality: 'partial';
  snapshot_generated_at: string;
  snapshot_age_seconds: number;
}

/** Staging-only, owner-only read-only QBO sandbox AR count check (GET /api/finance/ar-payment-preview). */
export interface ARPaymentPreviewV1 {
  source_system: 'qbo_sandbox';
  source_quality: 'partial';
  as_of: string;
  status: 'aligned_not_certified' | 'variance_detected' | 'not_assessed';
  reason: 'other_adjustments_or_missing_links_possible' | 'complete_source_coverage_unverified' | null;
  invoice_count: number | null;
  linked_invoice_count: number | null;
  variance_invoice_count: number | null;
  partially_paid_invoice_count: number | null;
  unapplied_payment_count: number | null;
  /** null when credit memos were not part of the evidence (never a guessed 0). */
  credit_memo_count?: number | null;
  accounting_reconciled: false;
  financial_write_authorized: false;
}

/** Source figures the weekly report was written from (GET /api/briefing/weekly). */
export interface WeeklyReportFiguresV1 {
  sales_this_week: number;
  invoices_this_week: number;
  sales_prior_week: number;
  invoices_prior_week: number;
  sales_30d: number;
  accounts_total: number;
  accounts_slowing: number;
  accounts_at_risk: number;
  accounts_dormant: number;
  accounts_unscored: number;
  inventory_critical: number;
  inventory_low: number;
  inventory_unassessed: number;
}

export interface WeeklyReportV1 {
  status: 'ready';
  report_text: string;
  /** Calendar dates (YYYY-MM-DD), inclusive */
  period_start: string;
  period_end: string;
  language: string;
  source_quality: 'partial';
  figures: WeeklyReportFiguresV1;
  generated_at: string | null;
}

export interface WeeklyReportRunV1 {
  status: 'succeeded' | 'failed';
  reason: 'source_unavailable' | 'generation_failed' | 'storage_failed' | null;
  period_start: string;
  period_end: string;
  attempted_at: string | null;
}

/** Latest stored weekly report and the outcome of the latest run; either may be null. */
export interface WeeklyReportResponseV1 {
  report: WeeklyReportV1 | null;
  last_run: WeeklyReportRunV1 | null;
}

export interface InventoryAlert {
  item_id: string;
  product_name: string;
  total_qty: number;
  weeks_remaining: number | null;
  stock_status: 'low' | 'critical' | 'out_of_stock';
  needs_po: boolean;
  /** Reorder point set in QuickBooks; null when none is set. */
  reorder_point?: number | null;
}

export interface PriorityEmail {
  id: string;
  thread_id: string;
  from: string;
  from_email: string;
  subject: string;
  snippet: string;
  ai_summary: string;
  ai_priority: 'high' | 'medium' | 'low';
  ai_action_needed: string;
  received_at: string;
  is_read: boolean;
  labels: string[];
}

export interface SalesDataPoint {
  date: string;
  revenue: number;
  order_count: number;
}

export interface SalesSummary {
  total_revenue: number;
  order_count: number;
  avg_order_value: number;
  top_account: string;
  vs_prior_period_pct: number;
  chart_data: SalesDataPoint[];
}

export interface Account {
  id: string;
  name: string;
  email: string;
  phone: string;
  state: string;
  health_status: 'healthy' | 'slowing' | 'at_risk' | 'dormant' | 'unknown';
  health_score: number;
  last_order_date: string | null;
  /** null when QuickBooks did not report a balance. */
  current_balance: number | null;
  avg_order_value: number;
  assigned_rep: string | null;
  assigned_rep_id?: string | null;
}

export interface Draft {
  id: string;
  action_type: string;
  content: Record<string, unknown>;
  created_at: string;
  status: 'pending' | 'approved' | 'rejected';
}

export interface ActionApprovalResult {
  draft_id: string;
  status: string;
  execution_status?: string;
  already_processed?: boolean;
}

/** Body of POST /api/actions/approve/{id}. */
export interface ActionApprovalRequest {
  edited_content?: Record<string, unknown>;
  /** The approver agreed to share the money amounts in this message with its outside recipient. */
  financial_disclosure_approved?: boolean;
  /** The approver checked an outside address that was never emailed before. */
  recipient_approved?: boolean;
}

export type DeliveryStatus =
  | 'not_queued' | 'queued' | 'paused' | 'sending' | 'retrying'
  | 'sent' | 'failed' | 'needs_check' | 'unknown';

/** One approved draft and whether its email went out (GET /api/actions/recent). */
export interface RecentDelivery {
  draft_id: string;
  action_type: string;
  recipient: string;
  subject: string;
  approved_at: string | null;
  delivery_status: DeliveryStatus;
  reason_code: string | null;
  attempts: number;
  next_attempt_at: string | null;
  sent_at: string | null;
}

export interface AgentStatus {
  connected: boolean;
  last_seen: string | null;
  agent_version: string | null;
  platform: string | null;
}

export interface FollowUpNote {
  id: string;
  text: string;
  account_name?: string;
  due_date?: string;
  done: boolean;
  created_at: string;
}

export interface IntegrationStatus {
  connected: boolean;
  needs_reconnect?: boolean;
  connected_at?: string | null;
  realm_id?: string | null;
  end_user_id?: string | null;
}

export interface CompanySettingsData {
  timezone?: string | null;
  preferred_language?: string | null;
  morning_briefing_enabled?: boolean | null;
  alert_email?: string | null;
}

export interface OnboardingStepItem {
  id: 'accounting' | 'briefing' | 'compliance' | 'team';
  title: string;
  description: string;
  completed: boolean;
  detail: string;
}

export interface DesktopDownloadLinks {
  version: string;
  release_page: string;
  windows_exe: string;
  windows_msi: string;
  mac_apple_silicon_dmg: string;
  mac_intel_dmg: string;
}

export interface OnboardingStatusResponse {
  completed_steps: number;
  total_steps: number;
  is_complete: boolean;
  owner_email: string;
  alert_email: string;
  preferred_language: string;
  steps: OnboardingStepItem[];
  desktop_downloads: DesktopDownloadLinks;
}

export interface IntegrationsResponse {
  quickbooks_online:  IntegrationStatus;
  quickbooks_desktop: IntegrationStatus;
  gmail:              IntegrationStatus;
  outlook:            IntegrationStatus;
  google_sheets:      IntegrationStatus;
}

export interface InboxItem {
  id: string;
  type: 'email' | 'approval' | 'alert' | 'health_event';
  priority: 'high' | 'medium' | 'low';
  title: string;
  body: string;
  source_id?: string;
  account_name?: string;
  is_read: boolean;
  created_at: string;
  metadata?: Record<string, unknown>;
}

// ── Compliance types ──────────────────────────────────────────────────────────

export interface ComplianceStatus { overall: 'ok'|'warning'|'critical'; critical_alerts: number; warning_alerts: number; active_states: number; total_products: number; deadlines_due_7_days: number; state_status: Record<string,string> }
export interface ComplianceAlert { id: string; alert_type: string; priority: 'critical'|'warning'|'info'; state_code: string; item_name: string; days_until: number; expiry_date: string; message: string; action_required: string; renewal_url: string; estimated_fee: number }
export interface ComplianceDeadline { deadline_type: string; state_code: string; due_date: string; frequency: string; action: string; notes: string }
export interface ComplianceDigest { date: string; critical_alerts: ComplianceAlert[]; warning_alerts: ComplianceAlert[]; upcoming_deadlines: ComplianceDeadline[]; state_status: Record<string,string>; cost_estimate_q: { licenses: number; brand_registrations: number; grand_total: number } }
export interface ShipmentCheckRequest { product_id: string; state_code: string; quantity_cases: number }
export interface ComplianceIssue { severity: string; issue: string; action: string; fee: number; state_code: string; category: string }
export interface ComplianceCheckResult { rules_confirmed?: boolean;
  approved: boolean; issues: ComplianceIssue[]; fees: Record<string,number>; total_compliance_cost: number }
export interface StateInfo { state_code: string; state_name: string; is_control_spirits: boolean; is_control_wine: boolean; brand_registration_required: boolean; priority_tier: number; regulator_url: string }
export interface StateRules { state_code: string; state_name: string; regulator_name: string; franchise_law: { exists: boolean; termination: string; notice_days: number }; excise_tax_per_gallon: Record<string,number>; is_control_spirits: boolean; is_control_wine: boolean }
export interface FeeEstimate { licenses: number; brand_registrations: number; grand_total: number; by_state: Record<string, Record<string,number>> }
export interface DistributorRisk { franchise_law_exists: boolean; termination_restriction: string; risk_level: 'low'|'medium'|'high'; notice_days_required: number; notes: string }
export interface ComplianceProduct { id: string; sku: string; name: string; product_type: string; abv_pct: number; country_of_origin: string }
export interface StateLicense { id: string; state_code: string; license_type: string; license_number: string; expiration_date: string; status: string; annual_fee: number }
export interface BrandRegistration { id: string; product_id: string; state_code: string; registration_number: string; expiration_date: string; status: string }
export interface FederalPermit { id: string; permit_type: string; permit_number: string; expiration_date: string; status: string }

export interface PricePostingRuleProgram {
  id: string;
  program_key: string;
  version: number;
  country_code: string;
  region_code: string;
  program_name: string;
  authority_title: string;
  authority_url: string;
  applicability_note: string;
  official_template_url: string | null;
  filing_deadline_rule: Record<string, unknown> | null;
  human_verified_for_tenant: boolean;
  submission_permitted: false;
}
export interface PricePostingRuleProgramsResponse {
  programs: PricePostingRuleProgram[];
  count: number;
  notice: string;
  agency_submission_enabled: false;
}
export interface PricePostingHumanReviewInput {
  rule_id: string;
  version: number;
  evidence_ref: string;
  review_note: string;
  checked_current_official_source: boolean;
  checked_tenant_license_applicability: boolean;
  acknowledged_no_filing_authority: boolean;
}
export interface PriceBookSourceItem {
  id: string;
  sku: string;
  package_label: string;
  market_code: string;
  channel: string;
  currency: string;
  list_price_per_case: string;
  effective_from: string;
  effective_to: string | null;
  revision: number;
  status: string;
  cost_snapshot_id: string | null;
  evidence_ref: string;
  approved_at: string | null;
}
export interface PriceBookSourceList {
  company_id: string;
  items: PriceBookSourceItem[];
  count_returned: number;
  next_offset: number | null;
  status: 'analysis_only';
  source: 'connected_data';
  price_changes_allowed: false;
  cost_source_certified: false;
}
export interface PricePostingReadinessRequest {
  program_key: string;
  price_book_ids: string[];
  effective_date: string;
}
export interface PricePostingSourceEvidence {
  price_book_id: string;
  sku: string;
  cost_snapshot_id: string | null;
  cost_basis_recorded_as_reconciled: boolean;
  matching_license_record_count: number;
  product_type_from_internal_registry: string | null;
  source_blockers: string[];
  independent_qbo_qbd_reconciliation_confirmed: false;
  license_authority_verified_by_regulator: false;
  warehouse_cost_coverage_certified: false;
}
export interface PricePostingCaptureReadinessResult {
  status: 'capture_prerequisites_only';
  provider_requested: 'qbo' | 'qbd';
  effective_date: string;
  items: Array<{
    price_book_id: string;
    sku: string;
    provider: 'qbo' | 'qbd';
    candidate_binding_count: number;
    candidate_provider_item_id_present: boolean;
    candidate_unit_basis: 'case' | 'single_unit' | 'unknown' | null;
    candidate_units_per_case: number | null;
    state: 'needs_human_source_mapping';
    blockers: string[];
  }>;
  not_mapped: number;
  ambiguous: number;
  real_provider_connection_verified: false;
  source_items_observed_live: false;
  provider_api_called: false;
  item_identity_certified: false;
  case_pack_verified: false;
  accounting_reconciled: false;
  safe_to_capture_live: false;
  observation_saved: false;
  ready_to_file: false;
  submission_permitted: false;
  price_published: false;
}

export interface PricePostingAccountingComparisonResult {
  status: 'internal_numeric_comparison_only';
  checks: Array<{
    price_book_id: string;
    sku: string;
    accounting_observation_id: string | null;
    provider: 'qbo' | 'qbd' | null;
    observed_amount_per_case: string | null;
    book_amount_per_case: string;
    numeric_comparison:
      | 'numeric_match_unverified' | 'numeric_difference' | 'not_comparable';
    blockers: string[];
  }>;
  numeric_matches_unverified: number;
  numeric_differences: number;
  uncomparable: number;
  independent_qbo_qbd_reconciliation_confirmed: false;
  warehouse_cost_coverage_verified: false;
  regulatory_requirements_verified: false;
  qbo_qbd_live_data_accessed: false;
  ready_to_file: false;
  submission_permitted: false;
  agency_template_generated: false;
  live_price_changed: false;
}

export interface PricePostingReadinessResult {
  program_key: string;
  region_code: string;
  human_rule_review_recorded: boolean;
  preliminary_state: 'blocked_for_review';
  blockers: string[];
  lines: Array<{
    price_book_id: string;
    sku: string;
    list_price_per_case: string | null;
    package_label: string | null;
    blockers: string[];
  }>;
  source_evidence: PricePostingSourceEvidence[];
  source_consistency: string;
  ready_to_file: false;
  submission_permitted: false;
  agency_template_generated: false;
  live_price_changed: false;
  qbo_qbd_live_data_accessed: false;
}

export interface InternalPricePostingCase {
  id: string;
  company_id: string;
  rule_id: string;
  rule_version: number;
  created_by: string;
  effective_date: string;
  price_book_snapshot: Array<{
    price_book_id: string;
    sku: string;
    list_price_per_case: string;
    status: string;
    revision: number;
    market_code: string;
  }>;
  source_fingerprint: string;
  state: 'internal_preparation_only';
  created_at: string;
}
export interface InternalPricePostingCaseList {
  items: InternalPricePostingCase[];
  next_offset: number | null;
  submission_permitted: false;
  agency_confirmation: false;
}
export interface InternalPreparationInput {
  program_key: string;
  rule_id: string;
  version: number;
  effective_date: string;
  price_book_ids: string[];
  acknowledged_no_filing_authority: boolean;
}
export interface InternalPreparationReceipt {
  preparation_id: string;
  audit_event_id: string;
  source_fingerprint: string;
  source_count: number;
  state: 'internal_preparation_only';
  submission_permitted: false;
  agency_confirmation: false;
  price_publication_permitted: false;
}
export type ExternalReferenceKind =
  | 'external_document_reference'
  | 'agency_message_reference'
  | 'rejection_reference';
export interface HumanExternalReferenceInput {
  kind: ExternalReferenceKind;
  external_reference: string;
  claimed_event_date: string | null;
  note: string;
  acknowledged_unverified: boolean;
}
export interface HumanExternalReference {
  id: string;
  preparation_id: string;
  reference_kind: ExternalReferenceKind;
  external_reference: string;
  claimed_event_date: string | null;
  note: string;
  provenance_status: 'human_reported_unverified';
}
export interface HumanExternalReferenceList {
  items: HumanExternalReference[];
  agency_confirmation: false;
  submission_permitted: false;
}
export interface HumanExternalReferenceReceipt {
  reference_id: string;
  audit_event_id: string;
  provenance_status: 'human_reported_unverified';
  agency_confirmation: false;
  submission_permitted: false;
}

export interface PricePostingRuleReviewReceipt {
  rule_id: string;
  version: number;
  review_id: string;
  audit_event_id: string;
  state: 'documentary_review_recorded';
  submission_permitted: false;
  price_publication_permitted: false;
  regulatory_deadlines_verified_by_this_action: false;
}


// ─── API surface ──────────────────────────────────────────────────────────────

export interface ConnectorRegistration {
  id: string;
  company_id: string;
  connector_type: string;
  connector_id: string;
  version: string;
  status: 'connected' | 'stale' | 'error' | 'disconnected';
  last_heartbeat: string | null;
  capabilities: string[];
  registered_at: string;
}

export interface ConnectorSyncLog {
  id: string;
  sync_type: string;
  entity_type: string;
  status: string;
  rows_fetched: number;
  rows_upserted: number;
  started_at: string;
  completed_at: string | null;
}

export const api = {
  get:    <T>(path: string)               => request<T>('GET',    path),
  post:   <T>(path: string, body: unknown) => request<T>('POST',   path, body),
  patch:  <T>(path: string, body: unknown) => request<T>('PATCH',  path, body),
  put:    <T>(path: string, body: unknown) => request<T>('PUT',    path, body),
  delete:         <T>(path: string)               => request<T>('DELETE', path),
  deleteWithBody: <T>(path: string, body: unknown) => request<T>('DELETE', path, body),
  /** Multipart file upload; the browser sets the Content-Type boundary. */
  /** A file, such as an Excel sheet. */
  download: (path: string) => request<Blob>('GET', path, undefined, (r) => r.blob()),
  upload: <T>(path: string, form: FormData) => request<T>('POST', path, form),

  connectors: {
    status:              () => api.get<{ connectors: ConnectorRegistration[] }>('/api/connectors/status'),
    detail:              (id: string) => api.get<{ connector: ConnectorRegistration; sync_logs: ConnectorSyncLog[] }>(`/api/connectors/status/${id}`),
    generateSecret:      () => api.post<{ install_secret: string; warning: string }>('/api/connectors/generate-install-secret', {}),
    dispatchTask:        (task_type: string, parameters?: Record<string, unknown>) =>
                           api.post<{ task_id: string; status: string; issued_at: string }>('/api/connectors/dispatch-task', { task_type, parameters: parameters ?? {} }),
  },

  dashboard: {
    summary:  ()          => api.get<DashboardSummary>('/api/dashboard/summary'),
    refresh:  ()          => api.post<{ status: string }>('/api/dashboard/refresh', {}),
    sales:    (days = 30) => api.get<SalesSummary>(`/api/dashboard/sales?days=${days}`),
    emails:   ()          => api.get<{ emails: PriorityEmail[] }>('/api/dashboard/emails'),
    notes:    ()          => api.get<{ notes: FollowUpNote[] }>('/api/dashboard/notes'),
    addNote:  (text: string, accountName?: string, dueDate?: string) =>
      api.post<FollowUpNote>('/api/dashboard/notes', { text, account_name: accountName, due_date: dueDate }),
    doneNote: (id: string) =>
      api.patch<FollowUpNote>(`/api/dashboard/notes/${id}`, { done: true }),
  },

  briefing: {
    today: () => api.get<BriefingTodayResponseV1>('/api/briefing/today'),
    weekly: () => api.get<WeeklyReportResponseV1>('/api/briefing/weekly'),
  },

  emails: {
    draftReply: (emailId: string) =>
      api.post<{ draft: string; subject: string }>('/api/dashboard/emails/draft-reply', { email_id: emailId }),
    markRead: (emailId: string) =>
      api.post<void>(`/api/dashboard/emails/${emailId}/mark-read`, {}),
  },

  actions: {
    pending: () => api.get<{ drafts: Draft[] }>('/api/actions/pending'),
    approve: (id: string, edits?: ActionApprovalRequest) =>
      api.post<ActionApprovalResult>(`/api/actions/approve/${id}`, edits ?? {}),
    recent:  () => api.get<{ items: RecentDelivery[]; automation_paused: boolean }>('/api/actions/recent'),
    reject:  (id: string, reason?: string) =>
      api.post<void>(`/api/actions/reject/${id}`, { reason: reason ?? 'Rejected by user' }),
  },

  inbox: {
    feed:     (filter?: string) =>
      api.get<{ items: InboxItem[]; unread_count: number }>(
        `/api/inbox${filter && filter !== 'all' ? `?type=${filter}` : ''}`,
      ),
    markRead: (id: string) => api.patch<void>(`/api/inbox/${id}/read`, {}),
  },

  accounts: {
    list: () => api.get<{ accounts: Account[]; total: number; reps_known?: boolean }>('/api/accounts/?limit=5000'),
    reps: () => api.get<{ reps: { id: string; name: string }[] }>('/api/accounts/reps/list'),
    assignMany: (account_ids: string[], rep_id: string | null) =>
      api.put<{ count: number; assigned_rep_id: string | null; assigned_rep: string | null }>('/api/accounts/reps/assign', { account_ids, rep_id }),
  },

  inventory: {
    list: () => api.get<{ items: InventoryAlert[] }>('/api/inventory'),
  },

  agent: {
    status: () => api.get<AgentStatus>('/api/agent/status'),
  },

  settings: {
    getCompany: () =>
      api.get<{ settings: CompanySettingsData; company_id: string }>('/api/settings/'),
    updateCompany: (patch: CompanySettingsData) =>
      api.patch<{ status: string; settings: CompanySettingsData }>('/api/settings/', patch),
    integrations: () => api.get<IntegrationsResponse>('/api/settings/integrations'),
    getMyLanguage: () =>
      api.get<{ preferred_language: string }>('/api/settings/me/language'),
    updateMyLanguage: (preferred_language: 'English' | 'Spanish') =>
      api.patch<{ status: string; preferred_language: string }>(
        '/api/settings/me/language', { preferred_language },
      ),
    onboarding: () => api.get<OnboardingStatusResponse>('/api/settings/onboarding'),
    qboConnectUrl: () => api.get<{ url: string }>('/auth/qbo/connect-url'),
    qboDisconnect: () => api.delete<{ status: string }>('/auth/qbo/disconnect'),
    gmailConnectUrl: () => api.get<{ url: string }>('/auth/gmail/connect-url'),
    gmailDisconnect: () => api.delete<{ status: string }>('/auth/gmail/disconnect'),
    outlookConnectUrl: () => api.get<{ url: string }>('/auth/outlook/connect-url'),
    outlookDisconnect: () => api.delete<{ status: string }>('/auth/outlook/disconnect'),
    saveQBD: (endUserId: string) =>
      api.post<{ status: string; end_user_id: string }>('/api/settings/integrations/qbd', { end_user_id: endUserId }),
    disconnectQBD: () => api.delete<{ status: string }>('/api/settings/integrations/qbd'),
  },

  finance: {
    arPaymentPreview: () => api.get<ARPaymentPreviewV1>('/api/finance/ar-payment-preview'),
  },

  setup: {
    qbdStart: () =>
      api.post<{ auth_flow_url: string; end_user_id: string; connection_id: string }>(
        '/api/setup/qb-desktop/start', {}
      ),
    qbdStatus: () =>
      api.get<{ connected: boolean; status: string; message: string }>(
        '/api/setup/qb-desktop/status'
      ),
  },

  feed: {
    list:    (unreadOnly = false) => api.get<{ events: FeedEvent[]; unread_count: number }>(`/api/feed/?unread_only=${unreadOnly}`),
    read:    (id: string) => api.post<{ status: string }>(`/api/feed/${id}/read`, {}),
    dismiss: (id: string) => api.post<{ status: string }>(`/api/feed/${id}/dismiss`, {}),
  },

  auth: {
    login: (email: string, password: string) =>
      api.post<
        | { access_token: string; token_type: string; company_id: string; role: string; requires_2fa?: false }
        | { requires_2fa: true; pre_auth_token: string }
      >('/auth/login', { email, password }),
    verify2fa: (pre_auth_token: string, totp_code: string) =>
      api.post<{ access_token: string; token_type: string; company_id: string; role: string }>(
        '/auth/login', { pre_auth_token, totp_code },
      ),
    logout: endServerSession,
  },

  // ── Compliance types ──────────────────────────────────────────────────────────

  compliance: {
    getStatus: () => api.get<ComplianceStatus>('/api/compliance/status'),
    getAlerts: (days = 90) => api.get<unknown>(`/api/compliance/alerts?days=${days}`).then(value => complianceList<ComplianceAlert>(value, 'alerts')),
    getDeadlines: (days = 30) => api.get<unknown>(`/api/compliance/deadlines?days=${days}`).then(value => complianceList<ComplianceDeadline>(value, 'deadlines')),
    getDigest: () => api.get<ComplianceDigest>('/api/compliance/digest'),
    checkShipment: (body: ShipmentCheckRequest) => api.post<ComplianceCheckResult>('/api/compliance/check-shipment', body),
    listStates: () => api.get<unknown>('/api/compliance/states').then(value => complianceList<StateInfo>(value, 'states')),
    getStateRules: (code: string) => api.get<StateRules>(`/api/compliance/states/${code}`),
    getFeeEstimate: (states: string[]) => api.get<FeeEstimate>(`/api/compliance/fee-estimate?states=${states.join(',')}`),
    getDistributorRisk: (state: string) => api.get<DistributorRisk>(`/api/compliance/distributor-risk/${state}`),
    getProducts: () => api.get<unknown>('/api/compliance/products').then(value => complianceList<ComplianceProduct>(value, 'products')),
    getLicenses: () => api.get<unknown>('/api/compliance/licenses').then(value => complianceList<StateLicense>(value, 'licenses')),
    getBrandRegistrations: () => api.get<unknown>('/api/compliance/brand-registrations').then(value => complianceList<BrandRegistration>(value, 'brand_registrations')),
    getFederalPermits: () => api.get<unknown>('/api/compliance/federal-permits').then(value => complianceList<FederalPermit>(value, 'federal_permits')),

    // Setup
    getSetupStatus: () => api.get<{is_setup: boolean; missing: string[]; products_count: number; licenses_count: number; federal_permits_count: number; distributors_count: number; brand_registrations_count: number}>('/api/compliance/setup-status'),

    // CRUD — products
    createProduct: (body: object) => api.post<object>('/api/compliance/products', body),
    updateProduct: (id: string, body: object) => api.put<object>(`/api/compliance/products/${id}`, body),
    deleteProduct: (id: string) => api.delete<{deleted: boolean}>(`/api/compliance/products/${id}`),

    // CRUD — licenses
    createLicense: (body: object) => api.post<object>('/api/compliance/licenses', body),
    updateLicense: (id: string, body: object) => api.put<object>(`/api/compliance/licenses/${id}`, body),
    deleteLicense: (id: string) => api.delete<{deleted: boolean}>(`/api/compliance/licenses/${id}`),

    // CRUD — brand registrations
    createBrandRegistration: (body: object) => api.post<object>('/api/compliance/brand-registrations', body),
    updateBrandRegistration: (id: string, body: object) => api.put<object>(`/api/compliance/brand-registrations/${id}`, body),
    deleteBrandRegistration: (id: string) => api.delete<{deleted: boolean}>(`/api/compliance/brand-registrations/${id}`),

    // CRUD — federal permits
    createFederalPermit: (body: object) => api.post<object>('/api/compliance/federal-permits', body),
    updateFederalPermit: (id: string, body: object) => api.put<object>(`/api/compliance/federal-permits/${id}`, body),
    deleteFederalPermit: (id: string) => api.delete<{deleted: boolean}>(`/api/compliance/federal-permits/${id}`),

    // CRUD — distributors
    getDistributors: () => api.get<{count: number; distributors: object[]}>('/api/compliance/distributors'),
    createDistributor: (body: object) => api.post<object>('/api/compliance/distributors', body),
    updateDistributor: (id: string, body: object) => api.put<object>(`/api/compliance/distributors/${id}`, body),
    deleteDistributor: (id: string) => api.delete<{deleted: boolean}>(`/api/compliance/distributors/${id}`),

    // CRUD — COLAs (Certificate of Label Approval)
    getColas: () => api.get<unknown>('/api/compliance/colas').then(value => complianceList<object>(value, 'colas')),
    createCola: (body: object) => api.post<object>('/api/compliance/colas', body),
    updateCola: (id: string, body: object) => api.put<object>(`/api/compliance/colas/${id}`, body),
    deleteCola: (id: string) => api.delete<{deleted: boolean}>(`/api/compliance/colas/${id}`),

    // Import
    importRows: (body: {entity_type: string; rows: object[]}) => api.post<{imported: number; errors: object[]; total_rows: number}>('/api/compliance/import', body),
  },

  pricePreparations: {
    list: () =>
      api.get<InternalPricePostingCaseList>('/api/insights/price-preparations?limit=50'),
    create: (body: InternalPreparationInput) =>
      api.post<InternalPreparationReceipt>('/api/insights/price-preparations', body),
    listReferences: (id: string) =>
      api.get<HumanExternalReferenceList>(
        `/api/insights/price-preparations/${encodeURIComponent(id)}/references`,
      ),
    addReference: (id: string, body: HumanExternalReferenceInput) =>
      api.post<HumanExternalReferenceReceipt>(
        `/api/insights/price-preparations/${encodeURIComponent(id)}/references`, body,
      ),
  },

  pricePosting: {
    listPrograms: () =>
      api.get<PricePostingRuleProgramsResponse>('/api/insights/price-posting/programs'),
    listSourcePrices: () =>
      api.get<PriceBookSourceList>('/api/insights/price-book?limit=100'),
    previewReadiness: (body: PricePostingReadinessRequest) =>
      api.post<PricePostingReadinessResult>('/api/insights/price-posting/readiness', body),
    compareAccounting: (body: { price_book_ids: string[] }) =>
      api.post<PricePostingAccountingComparisonResult>(
        '/api/insights/price-posting-accounting/compare', body,
      ),
    previewCaptureReadiness: (body: {
      provider: 'qbo' | 'qbd'; effective_date: string; price_book_ids: string[];
    }) => api.post<PricePostingCaptureReadinessResult>(
      '/api/insights/price-posting-capture/readiness', body,
    ),
    recordHumanReview: (programKey: string, body: PricePostingHumanReviewInput) =>
      api.post<PricePostingRuleReviewReceipt>(
        `/api/insights/price-posting/programs/${encodeURIComponent(programKey)}/review`, body,
      ),
  },

  logistics: {
    reorderQueue: (skuData: unknown[]) =>
      api.post('/api/logistics/reorder/evaluate', { skus: skuData }),
    generatePos: (packages: unknown[], supplierConfigs: Record<string, unknown>) =>
      api.post('/api/logistics/po/generate', { approved_packages: packages, supplier_configs: supplierConfigs }),
    parseVendorResponse: (data: unknown) =>
      api.post('/api/logistics/vendor/parse-response', data),
    parseFreightInvoice: (data: unknown) =>
      api.post('/api/logistics/freight/parse-invoice', data),
    logCustomsHold: (data: unknown) =>
      api.post('/api/logistics/customs/hold', data),
    demurrageRisk: (data: unknown) =>
      api.post('/api/logistics/customs/demurrage-risk', data),
    processReceipt: (data: unknown) =>
      api.post('/api/logistics/receipt/process', data),
    reconcileCosts: (data: unknown) =>
      api.post('/api/logistics/cost/reconcile', data),
    monthlyReport: () =>
      api.get('/api/logistics/report/monthly'),
    describeModule: () =>
      api.get('/api/logistics/describe'),
  },

  /** SSE conversation stream: token refresh, complete-frame parsing and fail-closed completion. */
  async *streamChat(
    message: string,
    conversationId?: string,
    context?: LolaContext,
  ): AsyncGenerator<{ text: string; conversationId?: string }> {
    const body = JSON.stringify({ message, conversation_id: conversationId, ...(context ? { context } : {}) });
    const call = (token: string | null) => fetch(`${API_BASE}/api/chat/message`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body,
    });

    let response = await call(getToken());
    if (response.status === 401) {
      if (!_refreshing) {
        _refreshing = _tryRefresh().finally(() => { _refreshing = null; });
      }
      const newToken = await _refreshing;
      if (!newToken) {
        localStorage.removeItem('secretary_token');
        clearDeviceCopy();
        localStorage.removeItem('secretary_company_id');
        localStorage.removeItem('secretary_role');
        window.location.href = '/login';
        throw new Error('Session expired. Please sign in again.');
      }
      response = await call(newToken);
    }
    if (!response.ok) throw await responseError(response);
    if (!response.body) throw new Error('Lola response has no stream.');

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    let completed = false;
    let hasText = false;

    try {
      while (true) {
        const { done, value } = await reader.read();
        if (value) buffer += decoder.decode(value, { stream: true });
        if (done) buffer += decoder.decode();
        const lines = buffer.split('\n');
        buffer = lines.pop() ?? '';
        if (done && buffer) {
          lines.push(buffer);
          buffer = '';
        }
        for (const line of lines) {
          if (!line.startsWith('data: ')) continue;
          const data = line.slice(6).trim();
          if (!data || data === '[DONE]') continue;
          let payload: Record<string, unknown>;
          try {
            const value = JSON.parse(data) as unknown;
            if (!value || typeof value !== 'object' || Array.isArray(value)) continue;
            payload = value as Record<string, unknown>;
          } catch {
            continue;
          }
          if (typeof payload.error === 'string') {
            throw Object.assign(new Error(payload.error), { code: 'lola_failed' });
          }
          if (payload.done === true) completed = true;
          const conversationId = typeof payload.conversation_id === 'string'
            ? payload.conversation_id : undefined;
          if (typeof payload.text === 'string' && payload.text.length > 0) {
            hasText = true;
            yield { text: payload.text, conversationId };
          } else if (conversationId) {
            yield { text: '', conversationId };
          }
        }
        if (done) break;
      }
    } finally {
      reader.releaseLock();
    }
    if (!completed || !hasText) {
      throw new Error('Lola response was incomplete. Please try again.');
    }
  },

};
