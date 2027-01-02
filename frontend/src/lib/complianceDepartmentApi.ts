import { api } from './api';

const BASE = '/api/compliance/department';

export interface RulebookRule {
  id: string;
  rule_key: string;
  rule_kind: string;
  jurisdiction_code: string;
  product_category: string;
  title: string;
  scope: 'company' | 'shared_seed';
  value_decimal: string | null;
  value_unit: string | null;
  value_text: string | null;
  source_url: string | null;
  last_checked_at: string | null;
  status: string;
  effective_status: string;
  usable_as_fact: boolean;
  next_recheck_due: string | null;
  version: number;
}

export interface RulebookList {
  count: number;
  status_counts: Record<string, number>;
  rules: RulebookRule[];
  notice: string;
}

export interface CalendarEntry {
  date: string;
  title: string;
  kind: string;
  source_type: string;
  verified_deadline: boolean;
  source_url?: string | null;
}

export interface ComplianceCalendar {
  today: string;
  entries: CalendarEntry[];
  overdue_count: number;
  needs_confirmation: { title: string; source_url?: string | null; message?: string }[];
}

export interface JourneyItem {
  id: string;
  stage: string;
  item_type: string;
  title: string;
  status: string;
  sku: string | null;
  jurisdiction_code: string | null;
  expires_on: string | null;
  brand_name?: string | null;
  reference_number?: string | null;
  checklist?: { label: string; done: boolean }[];
  details?: { order?: number; file?: string };
  reminder: { level: string; days_left: number } | null;
}

export interface ExciseDraft {
  id: string;
  scope: string;
  jurisdiction_code: string;
  period_start: string;
  period_end: string;
  status: string;
  blockers: { line: number; reason: string; source_url?: string | null }[];
  grand_total_tax_due: string | null;
}

export type RecallStatus = 'open' | 'investigating' | 'notifying' | 'retrieving' | 'closed';

export interface Recall {
  id: string;
  sku: string;
  lot_code: string;
  reason: string;
  severity: 'undetermined' | 'low' | 'medium' | 'high';
  status: RecallStatus;
  affected: {
    traceability_connected: boolean;
    shipments: { customer_id: string; customer_name: string; invoice_ref: string; shipped_on: string; quantity_cases: string }[];
  };
  steps: { label: string; done: boolean }[];
  opened_at: string;
  closed_at: string | null;
}

export interface RecallEvent {
  event_type: string;
  from_status: string | null;
  to_status: string | null;
  note: string;
  created_at: string;
}

export type TaxState = 'NY' | 'NJ' | 'FL';
export type TaxClass = 'still_wine' | 'sparkling_wine' | 'carbonated_wine' | 'cider' | 'beer' | 'spirits' | 'non_alcoholic';

export interface OfficialRule {
  key: string;
  title: string;
  jurisdiction: string;
  topic: 'alcohol' | 'fda' | 'organic' | 'hemp' | 'tax_rate';
  value: string;
  note: string;
  source_url: string;
  before: string | null;
  corrects: boolean;
  state: 'confirmed' | 'recheck' | 'needs_confirmation';
}

export interface TaxPeriod {
  state: TaxState;
  period_start: string;
  period_end: string;
  due_on: string | null;
  deadline_confirmed: boolean;
  report_id: string | null;
  report_status: string | null;
}

export interface TaxLine {
  sku: string; description: string; product_category: string; units: string; abv_pct: string;
  wine_gallons: string; liters?: string; area?: string; rate: string | null; rate_unit: string | null;
  city_tax?: string | null; tax_due: string | null;
}

export interface TaxReport extends Omit<ExciseDraft, 'blockers'> {
  lines: TaxLine[];
  blockers: { reason: string; message?: string; line?: number; source_url?: string | null }[];
  source_label: string;
  external_reference?: string | null;
}

export interface TaxProduct {
  item_id: string; name: string; sku: string; sold_by: 'case' | 'bottle';
  tax_class: TaxClass | null; abv_pct: string | null; bottle_ml: string | null; bottles_per_case: string | null;
  guess: Partial<Record<'tax_class' | 'abv_pct' | 'bottle_ml' | 'bottles_per_case', string>>;
  missing: string[];
}

export interface TaxProductInput {
  item_id: string; tax_class: TaxClass; sold_by: 'case' | 'bottle';
  abv_pct?: string; bottle_ml?: string; bottles_per_case?: number;
}

export interface UnfiledBrand {
  brand: string;
  products: { item_id: string; name: string }[];
  guess: { tax_class: TaxClass | null; abv_pct: string | null };
}

export interface NewBrandInput {
  brand: string; tax_class: TaxClass; abv_pct?: string; imported: boolean; states: TaxState[];
  organic: boolean; hemp: boolean; flavored: boolean; qb_item_ids: string[]; supplier_email?: string; language: 'en' | 'es';
}

export interface NewBrandResult {
  items: JourneyItem[]; warnings: string[]; missing: string[];
  email: { subject: string; body: string }; email_waiting_for_approval: boolean;
}

export interface TradeCheck {
  overall: 'within_verified_limits' | 'needs_person_review' | 'blocked_by_verified_rule';
  findings: { jurisdiction_code: string; outcome: string; explanation: string; source_url: string | null }[];
}

export interface MarketOptions {
  states: string[]; programs: string[]; categories: string[];
  research_sources: Record<string, string>; checklist: Record<string, string>; agency_directory: string;
}
export interface MarketApplicationInput {
  request_id: string; home_state: string; destination_state: string; program: string; category: string; activity: string;
}
export type MarketStatus = 'draft' | 'ready_for_review' | 'signed_off' | 'submitted_externally' | 'accepted' | 'rejected' | 'void';
export interface MarketApplication extends Omit<MarketApplicationInput, 'request_id'> {
  id: string; status: MarketStatus; created_at: string; submitted_reference?: string;
  source_url?: string; checklist?: string[]; review_note?: string; authorization_number?: string;
  certificate_url?: string; issued_on?: string; expires_on?: string; no_expiry_attested?: boolean;
  renewal: { days_left: number; level: 'expired' | 'due_soon' | 'recorded' } | null;
  filing_route?: { mode: string; agency: string; url: string; instructions?: string; steps: string[] };
  clearance: 'not_determined';
}
export interface MarketSummary {
  count: number; status_counts: Record<string, number>; renewal_attention: number; clearance: "not_determined";
}
export interface MarketDecision {
  status: MarketStatus; note?: string; source_url?: string; checklist?: string[];
  external_reference?: string; authorization_number?: string; certificate_url?: string;
  issued_on?: string; expires_on?: string; no_expiry_attested?: boolean;
}
export interface CatalogReadiness {
  count: number; matched: number;
  products: { item_id: string; name: string; sku: string; status: 'matched' | 'missing_sku' | 'duplicate_sku' | 'missing_registry' }[];
}

export const complianceDepartmentApi = {
  coverage: (state: string, category: string) => api.get<{ topics: { topic: string; status: string; source_url?: string; last_checked_at?: string }[]; notice: string }>(`${BASE}/controls/coverage?state=${encodeURIComponent(state)}&category=${encodeURIComponent(category)}`),
  attention: () => api.get<{ items: { key: string; title: string; detail: string; urgent: boolean }[] }>(`${BASE}/controls/attention`),
  marketOptions: () => api.get<MarketOptions>(`${BASE}/market-access/options`),
  marketApplications: () => api.get<{ applications: MarketApplication[]; summary: MarketSummary }>(`${BASE}/market-access/applications`),
  marketCreate: (body: MarketApplicationInput) => api.post<MarketApplication>(`${BASE}/market-access/applications`, body),
  marketStatus: (id: string, body: MarketDecision) => api.post<MarketApplication>(`${BASE}/market-access/applications/${encodeURIComponent(id)}/status`, body),
  marketHistory: (id: string) => api.get<{ events: RecallEvent[] }>(`${BASE}/market-access/applications/${encodeURIComponent(id)}/history`),
  marketCatalog: () => api.get<CatalogReadiness>(`${BASE}/market-access/catalog`),
  official: () => api.get<{ rules: OfficialRule[]; read_on: string; confirmed: number; count: number }>(`${BASE}/official`),
  confirmOfficial: (keys: string[]) =>
    api.post<{ confirmed: number }>(`${BASE}/official/confirm`, { keys, checked_official_link: true }),
  lawWatch: () => api.get<{ running: boolean; topics: { topic: string; on: boolean; last_checked: string | null }[] }>(`${BASE}/law-watch`),
  startLawWatch: () => api.post<{ started: boolean }>(`${BASE}/law-watch/start`, {}),
  taxPeriods: () => api.get<{ periods: TaxPeriod[] }>(`${BASE}/excise/periods`),
  taxFromQuickBooks: (state: TaxState) =>
    api.post<{ report: TaxReport | null; message?: string }>(`${BASE}/excise/from-quickbooks`, { state }),
  taxReport: (id: string) => api.get<TaxReport>(`${BASE}/excise/drafts/${id}`),
  taxReportStatus: (id: string, body: { status: string; external_reference?: string }) =>
    api.post<TaxReport>(`${BASE}/excise/drafts/${id}/status`, body),
  taxProducts: () => api.get<{ products: TaxProduct[]; ready: number; count: number }>(`${BASE}/excise/products`),
  saveTaxProducts: (products: TaxProductInput[]) => api.post<{ saved: number }>(`${BASE}/excise/products`, { products }),
  unfiledBrands: () => api.get<{ brands: UnfiledBrand[]; count: number }>(`${BASE}/journey/unfiled`),
  startBrand: (body: NewBrandInput) => api.post<NewBrandResult>(`${BASE}/journey/new-brand`, body),
  noFileNeeded: (brand: string, qb_item_ids: string[]) =>
    api.post<{ saved: boolean }>(`${BASE}/journey/no-file-needed`, { brand, qb_item_ids }),
  journeyStatus: (id: string, body: { status: string; expires_on?: string; reference_number?: string; checklist?: { label: string; done: boolean }[] }) =>
    api.post<JourneyItem>(`${BASE}/journey/items/${id}/status`, body),
  addCalendarEntry: (body: { title: string; due_on: string }) => api.post<{ id: string }>(`${BASE}/calendar/entries`, body),
  tradeCheck: (body: { kind: string; value_usd: string; jurisdictions: string[]; product_category: string }) =>
    api.post<TradeCheck>(`${BASE}/trade-practice/check`, body),
  recalls: () => api.get<{ recalls: Recall[] }>(`${BASE}/recalls`),
  openRecall: (body: { sku: string; lot_code: string; reason: string; severity: string }) =>
    api.post<Recall>(`${BASE}/recalls`, body),
  recallStatus: (id: string, body: { status: RecallStatus; note: string }) =>
    api.post<Recall>(`${BASE}/recalls/${id}/status`, body),
  recallStep: (id: string, body: { step: number; done: boolean }) =>
    api.post<Recall>(`${BASE}/recalls/${id}/steps`, body),
  recallHistory: (id: string) => api.get<{ events: RecallEvent[] }>(`${BASE}/recalls/${id}/history`),
  listRules: (jurisdiction?: string) =>
    api.get<RulebookList>(`${BASE}/rulebook/rules${jurisdiction ? `?jurisdiction=${encodeURIComponent(jurisdiction)}` : ''}`),
  verifyRule: (id: string, body: { source_url: string; note: string; value_decimal?: string; value_text?: string }) =>
    api.post<RulebookRule>(`${BASE}/rulebook/rules/${id}/verify`, body),
  calendar: (days = 90) => api.get<ComplianceCalendar>(`${BASE}/calendar?days=${days}`),
  journey: () => api.get<{ items: JourneyItem[] }>(`${BASE}/journey/items`),
  createJourneyItem: (body: { item_type: string; title: string; sku?: string; expires_on?: string; jurisdiction_code?: string }) =>
    api.post<JourneyItem>(`${BASE}/journey/items`, body),
  excisedrafts: () => api.get<{ drafts: ExciseDraft[] }>(`${BASE}/excise/drafts`),
  csvUrl: (id: string) => `${BASE}/excise/drafts/${id}/csv`,
};
