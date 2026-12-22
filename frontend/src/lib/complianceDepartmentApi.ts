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

export const complianceDepartmentApi = {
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
