import { api } from './api';

export type EmailCategory =
  | 'supplier_update' | 'order' | 'shipping_broker' | 'compliance' | 'customer_problem' | 'other';

export const CATEGORY_LABELS: Record<EmailCategory, string> = {
  order: 'Orders',
  customer_problem: 'Customer problems',
  shipping_broker: 'Shipping & broker',
  compliance: 'Compliance',
  supplier_update: 'Supplier updates',
  other: 'Other',
};

export interface SuggestedAction {
  kind: string;
  module: string | null;
  label: string;
  label_es?: string;
}

export interface TriagedEmail {
  id: string;
  provider: 'gmail' | 'outlook' | 'manual';
  direction?: 'sent' | 'received';
  recipient_email?: string | null;
  from_name: string;
  from_email: string;
  subject: string;
  snippet: string;
  received_at: string | null;
  language: 'en' | 'es' | 'unknown';
  category: EmailCategory;
  confidence: string | number;
  method: string;
  signals: string[];
  priority: 'high' | 'medium' | 'low';
  matters: boolean;
  suggested_action: SuggestedAction;
  status: 'open' | 'done' | 'dismissed';
  attachment_names: string[];
  created_at: string;
}

export interface FieldSource { file?: string; location?: string; excerpt?: string; value?: string }

export interface AttachmentExtraction {
  id: string;
  triage_id: string | null;
  filename: string;
  doc_kind: string;
  classification_confidence: string | number;
  route_module: 'cost_check' | 'order_queue' | 'receiving' | 'none';
  fields: Record<string, unknown>;
  provenance: Record<string, FieldSource | FieldSource[]>;
  items: Array<Record<string, unknown> & { source?: FieldSource }>;
  warnings: string[];
  status: 'pending_review' | 'accepted' | 'rejected';
}

export interface EmailDraftContent {
  to: string;
  subject: string;
  body: string;
  language: 'en' | 'es';
  generated_by: 'ai' | 'template' | 'user';
}

export interface EmailDraftResult {
  draft_id: string;
  status: string;
  content: EmailDraftContent;
}

export interface Followup {
  id: string;
  title: string;
  owner_name: string | null;
  due_date: string | null;
  status: 'open' | 'done' | 'dismissed';
  extraction_method: string;
  source_title: string;
  provenance: { line?: number; text?: string };
}

export interface MailAction {
  id: string;
  triage_id: string;
  kind: string;
  title: string;
  department: string;
  priority: string;
  next_action: string;
  due_date: string | null;
  amount: number | null;
  evidence: string;
  preview?: string | null;
  status: string;
  assigned_to: string | null;
  snooze_until: string | null;
  source: TriagedEmail;
}

export interface MailCenter {
  items: MailAction[];
  monitoring: boolean;
  level: number;
  can_manage: boolean;
  last_sync: string | null;
  last_error: string | null;
  impact: Record<string, number>;
  members: { id: string; name: string }[];
}

export interface MailActionUpdate {
  status?: 'done' | 'dismissed' | 'open';
  assigned_to?: string | null;
  snooze_until?: string | null;
}

const BASE = '/api/communications';
export const TRIAGE_LIMIT = 500;

export const communications = {
  center: () => api.get<MailCenter>(`${BASE}/center`),
  updateAction: (id: string, update: MailActionUpdate) =>
    api.patch<unknown>(`${BASE}/center/${encodeURIComponent(id)}`, update),
  setMonitoring: (settings: { monitoring: boolean; level: number }) =>
    api.put<unknown>(`${BASE}/center/settings`, settings),
  triage: (category?: EmailCategory | 'all') =>
    api.get<{ items: TriagedEmail[]; counts: Record<string, number>; total: number; other?: number }>(
      // The server counts and lists at most 500, so every counted email can be opened.
      `${BASE}/triage?limit=${TRIAGE_LIMIT}${category && category !== 'all' ? `&category=${category}` : ''}`,
    ),
  sync: () => api.post<{ created: number; skipped_existing: number; provider: string; more_may_remain?: boolean }>(
    `${BASE}/triage/sync`, { max_results: 25 },
  ),
  updateTriage: (id: string, update: { status?: 'done' | 'dismissed' | 'open'; category?: EmailCategory; remember_sender?: boolean }) =>
    api.patch<TriagedEmail>(`${BASE}/triage/${id}`, update),
  extract: (file: File, triageId?: string) => {
    const form = new FormData();
    form.append('file', file);
    if (triageId) form.append('triage_id', triageId);
    return api.upload<AttachmentExtraction>(`${BASE}/attachments/extract`, form);
  },
  extractions: (triageId?: string) =>
    api.get<{ items: AttachmentExtraction[] }>(
      `${BASE}/attachments${triageId ? `?triage_id=${encodeURIComponent(triageId)}` : ''}`,
    ),
  reviewExtraction: (id: string, decision: 'accepted' | 'rejected') =>
    api.post<{ id: string; status: string }>(`${BASE}/attachments/${id}/review`, { decision }),
  draftReply: (triageId: string, language?: 'en' | 'es', instructions?: string, body?: string) =>
    api.post<EmailDraftResult>(`${BASE}/drafts`, { triage_id: triageId, language, instructions: instructions ?? '',
      ...(body ? { body, use_ai: false } : {}),
    }),
  /** A new email Lola writes from a short instruction. It waits for approval. */
  draftNew: (email: { to: string; subject: string; purpose: string; language: 'en' | 'es' }) =>
    api.post<EmailDraftResult>(`${BASE}/drafts`, email),
  /** An email that is already written. It waits for approval like any other. */
  draftWritten: (email: { to: string; subject: string; body: string; language: 'en' | 'es' }) =>
    api.post<EmailDraftResult>(`${BASE}/drafts`, { ...email, use_ai: false }),
  meetingNotes: (notes: string, title: string) =>
    api.post<{ created: number; items: Followup[] }>(`${BASE}/meeting-notes`, { notes, title }),
  followups: () => api.get<{ items: Followup[] }>(`${BASE}/followups`),
  updateFollowup: (id: string, status: 'done' | 'dismissed' | 'open') =>
    api.patch<Followup>(`${BASE}/followups/${id}`, { status }),
};
