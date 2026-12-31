import { api } from './api';

export type AlertSource = 'feed' | 'inbox' | 'briefing' | 'compliance';
export type AlertAction = 'do_it' | 'edit' | 'snooze' | 'tell_me_more' | 'not_relevant';
export type SnoozePreset = '1h' | '4h' | 'tomorrow_morning' | 'next_week';

export interface FindingSource { label: string; url: string; kind: 'record' | 'official' }

export interface Finding {
  what_happened: string;
  why_it_matters: string;
  suggested_step: string;
  sources: FindingSource[];
  needs_human_confirmation: boolean;
  confirmation_note: string | null;
  official_url: string | null;
}

export interface AlertExplanation {
  summary: string[];
  facts: { field: string; value: string }[];
  sources: FindingSource[];
  urgency: 'urgent' | 'routine';
  urgency_reason: string;
  relevance: { weight: string; explanation: string };
  needs_human_confirmation: boolean;
  confirmation_note: string | null;
  grounding: string;
  lola_prompt: string;
}

export interface TapResult {
  action: AlertAction;
  status?: string;
  message?: string;
  draft_id?: string;
  snooze_until?: string;
  fields?: string[];
  official_url?: string | null;
  url?: string;
  explanation?: AlertExplanation;
}

export interface LolaFinding {
  source: AlertSource;
  item_id: string;
  alert_type: string;
  priority: 'high' | 'medium' | 'low';
  title: string;
  urgency: 'urgent' | 'routine';
  finding: Finding;
  relevance?: { weight: string; explanation: string; held_back: boolean };
}

export interface ScanRun {
  scan: string;
  label: string;
  last_run_at: string | null;
  run_by: string | null;
  results: Record<string, number>;
}

export interface QuietHoursPrefs {
  timezone: string;
  quiet_hours_enabled: boolean;
  quiet_start: string;
  quiet_end: string;
  quiet_weekends: boolean;
  urgent_rules?: string[];
}

export const alertActions = {
  tap: (body: { source: AlertSource; item_id: string; action: AlertAction;
    snooze_preset?: SnoozePreset; edited_content?: Record<string, string | number | boolean | null> }) =>
    api.post<TapResult>('/api/alerts/actions', body),
  findings: () => api.get<{ items: LolaFinding[]; held_back_count: number; snoozed_count: number }>('/api/alerts/findings'),
  checkedThisWeek: () => api.get<{ since: string; checked: ScanRun[]; not_checked_this_week: ScanRun[]; note: string }>(
    '/api/alerts/checked-this-week'),
  quietHours: () => api.get<QuietHoursPrefs>('/api/alerts/quiet-hours'),
  saveQuietHours: (prefs: QuietHoursPrefs) => api.put<QuietHoursPrefs>('/api/alerts/quiet-hours', prefs),
};

/** Only internal app paths or http(s) official links are ever rendered as links. */
export function safeFindingHref(url: string): string | null {
  if (url.startsWith('/') && !url.startsWith('//')) return url;
  try {
    const parsed = new URL(url);
    return parsed.protocol === 'https:' ? parsed.toString() : null;
  } catch {
    return null;
  }
}
