import { api } from './api';

/** Team Link — collaboration between each person's Lola. */

export interface TeamLinkPerson { display_name: string; role_label: string }

export interface TeamLinkCandidate { user_id: string; display_name: string; role_label: string; prompt: string }

export interface TeamLinkSuggestResult {
  topic: string;
  topic_label: string;
  can_answer_yourself: boolean;
  blocked: boolean;
  candidates: TeamLinkCandidate[];
}

export interface TeamLinkOutgoing {
  id: string;
  kind: 'ask' | 'share';
  topic: string;
  topic_label: string;
  question: string | null;
  with: TeamLinkPerson;
  status: 'pending' | 'delivered' | 'not_available' | 'cancelled';
  answer: string | null;
  auto_answered: boolean;
  created_at: string;
  delivered_at: string | null;
  seen: boolean;
}

export interface TeamLinkIncoming {
  id: string;
  kind: 'ask' | 'share';
  topic: string;
  topic_label: string;
  question: string;
  urgency: 'normal' | 'urgent';
  status: string;
  from: TeamLinkPerson;
  draft_answer: string | null;
  draft_sources: Array<{ tool?: string; status?: string }>;
  draft_prepared_at: string | null;
  final_answer: string | null;
  decision: string | null;
  created_at: string;
  expires_at: string;
  reminded: boolean;
}

export interface TeamLinkInbox {
  pending: TeamLinkIncoming[];
  waiting_busy: TeamLinkIncoming[];
  handled: TeamLinkIncoming[];
  escalations: Array<{ id: string; topic_label: string; requester: string; responder: string; created_at: string }>;
}

export interface TeamLinkSuggestion {
  id: string;
  topic: string;
  topic_label: string;
  prompt: string;
  trigger_kind: string;
  recipient_user_id: string;
  recipient: string;
  created_at: string;
}

export interface TeamLinkTopic { key: string; label: string; sensitive: boolean; hard_private: boolean }

export interface TeamLinkSettings {
  busy_mode: boolean;
  busy_until: string | null;
  private_topics: string[];
  always_ask_topics: string[];
  auto_answer_enabled: boolean;
  rules: Array<{ id: string; requester_user_id: string | null; requester: string | null; topic: string | null; enabled: boolean }>;
  company: {
    never_auto_topics: string[];
    blocked_topics: string[];
    expiry_hours: number;
    escalation_enabled: boolean;
    escalation_after_hours: number;
    escalation_user_id: string | null;
  };
  topics: TeamLinkTopic[];
  teammates: Array<{ user_id: string; display_name: string; role_label: string }>;
}

export interface TeamLinkOwnerEvent {
  id: string;
  event: string;
  topic_label: string;
  shared_by: string;
  shared_with: string;
  approved_by: string | null;
  answer_chars: number | null;
  created_at: string;
}

const base = '/api/team-link';

export const teamLink = {
  suggest: (question: string) => api.post<TeamLinkSuggestResult>(`${base}/suggest`, { question }),
  ask: (responder_id: string, question: string, urgency: 'normal' | 'urgent' = 'normal') =>
    api.post<TeamLinkOutgoing>(`${base}/requests`, { responder_id, question, urgency }),
  incoming: () => api.get<TeamLinkInbox>(`${base}/requests/incoming`),
  outgoing: () => api.get<{ requests: TeamLinkOutgoing[] }>(`${base}/requests/outgoing`),
  prepare: (id: string) => api.post<TeamLinkIncoming>(`${base}/requests/${id}/prepare`, {}),
  decide: (id: string, action: 'accept' | 'edit' | 'decline', answer?: string) =>
    api.post<TeamLinkIncoming>(`${base}/requests/${id}/decision`, answer === undefined ? { action } : { action, answer }),
  cancel: (id: string) => api.post<TeamLinkOutgoing>(`${base}/requests/${id}/cancel`, {}),
  feed: () => api.get<{ items: TeamLinkOutgoing[] }>(`${base}/feed`),
  seen: (id: string) => api.post<{ status: string }>(`${base}/requests/${id}/seen`, {}),
  share: (recipient_id: string, topic: string, answer: string, suggestion_id?: string) =>
    api.post<TeamLinkIncoming>(`${base}/shares`, suggestion_id ? { recipient_id, topic, answer, suggestion_id } : { recipient_id, topic, answer }),
  suggestions: () => api.get<{ suggestions: TeamLinkSuggestion[] }>(`${base}/suggestions`),
  dismiss: (id: string) => api.post<{ status: string }>(`${base}/suggestions/${id}/dismiss`, {}),
  settings: () => api.get<TeamLinkSettings>(`${base}/settings`),
  updateSettings: (changes: Partial<Pick<TeamLinkSettings, 'busy_mode' | 'private_topics' | 'always_ask_topics' | 'auto_answer_enabled'>>) =>
    api.patch<TeamLinkSettings>(`${base}/settings`, changes),
  addRule: (requester_id: string | null, topic: string | null) =>
    api.post<TeamLinkSettings>(`${base}/settings/rules`, {
      ...(requester_id ? { requester_id } : {}), ...(topic ? { topic } : {}),
    }),
  autoOff: (scope: 'all' | 'person' | 'topic' | 'rule', value?: string) =>
    api.post<TeamLinkSettings>(`${base}/settings/auto-off`, value ? { scope, value } : { scope }),
  updateCompanyPolicy: (changes: Partial<TeamLinkSettings['company']>) =>
    api.patch<TeamLinkSettings>(`${base}/company-policy`, changes),
  autoRecap: () => api.get<{ auto_answers: TeamLinkIncoming[] }>(`${base}/auto-recap`),
  ownerShared: () => api.get<{ events: TeamLinkOwnerEvent[] }>(`${base}/owner/shared`),
};
