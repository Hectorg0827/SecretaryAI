/** Supplier arrangements and bill backs. Money travels as text so no cent is lost. */
import { api } from './api';

const base = '/api/bill-backs';
export type Method = 'credit' | 'check';
export type Basis = 'promotion_share' | 'per_case' | 'percent_of_sales';
export type Proof = 'account_list' | 'invoice_list' | 'photos' | 'signed_form';
export type ClaimStatus = 'draft' | 'sent' | 'approved' | 'disputed' | 'part_paid' | 'paid' | 'short_paid' | 'cancelled';

export interface Arrangement {
  settlement_method?: Method | null; pays_basis?: Basis | null; pays_rate?: string | null; claim_deadline_days?: number | null; usual_pay_days?: number | null;
  proof_required?: Proof[] | null; contact_name?: string | null; contact_email?: string | null; notes?: string | null; no_bill_backs?: boolean | null;
}
export interface Supplier extends Arrangement { supplier_ref: string; saved: boolean; ready: boolean; has_promotions: boolean; questions: string[] }
export interface Claim {
  id: string; claim_number: string; supplier_ref: string; title: string; period_start: string; period_end: string; settlement_method: Method; status: ClaimStatus;
  claim_by: string | null; sent_on: string | null; expected_by: string | null; status_note: string; cases: string; terms: string; proof_required: Proof[];
  claimed_amount: string; approved_amount: string | null; received_amount: string; remaining: string; days_late: number;
  qb_state?: 'none' | 'sending' | 'sent' | 'failed'; qb_note?: string; qb_invoice_number?: string | null; qb_sent_to?: string | null; reminded_at?: string | null; reminders?: number;
}
export interface EvidenceLine { invoice: string; date: string; account: string; product: string; cases: string; net_sales: string; amount?: string }
export interface FullClaim extends Claim {
  can_send?: boolean; evidence: EvidenceLine[]; letter: string; contact_name: string | null; contact_email: string | null;
  payments: { method: Method; amount: string; reference: string; received_on: string }[];
}
export interface Ready {
  promotion_id: string; name: string; supplier_ref: string | null; start_date: string; end_date: string; ended: boolean; claim_by: string | null; days_left: number | null;
  amount: string | null; cases: string | null; why: string | null; can_bill: boolean; questions: string[];
}
export interface Match { kind: Method; id: string; date: string | null; reference: string; amount: string; why: string; strong: boolean }
export interface PastedSuppliers { rows: ({ supplier_ref: string } & Arrangement)[]; problems: { row: number; reason: string }[]; saved?: number }

// ── Requests that came in ──
export type DocumentKind = 'request' | Proof | 'other';
export interface RequestLine {
  n: number; text: string; removed?: boolean; status: 'matched' | 'assumed' | 'unclear'; note: string; supplier: string; candidates: string[]; product: string;
  cases: string; amount: string | null; account: string; invoice: string; date: string; issues: string[];
}
export interface RequestGroup { supplier: string; amount: string; lines: number; missing: string[]; waived: string[]; questions: string[]; method: Method | null; send_to: string; ready: boolean }
export interface BillBackRequest {
  id: string; code: string; source: 'email' | 'typed'; sender_name: string; sender_email: string; subject: string; raw_excerpt: string; warnings: string[]; status: 'review' | 'waiting';
  documents_asked_at: string | null; created_at: string; documents: { id: string; file_name: string; kind: DocumentKind; size_bytes: number; goes_to?: string }[];
  claims: { id: string; claim_number: string; supplier: string; qb_state: string; status: ClaimStatus; note: string; invoice: string | null }[];
  asked: { incomplete?: boolean; repeat?: string }; result: { lines: RequestLine[]; problems: string[]; groups: RequestGroup[]; start: string; end: string; total: string; program: string } | null;
}
export interface RequestSettings { read_email: boolean; send_on: boolean; qb_account_id: string | null; qb_account_name?: string | null }
export interface RequestsData {
  requests: BillBackRequest[]; settings: RequestSettings; sending: { on: boolean; why: string }; gathering: { collect_on: boolean; collect_times: string[] }; can_edit_settings: boolean;
}
export interface RequestReview {
  program?: string; start?: string; end?: string; total_ok?: boolean; complete_ok?: boolean; not_repeat?: boolean; lines?: Record<string, { supplier?: string; amount?: string; ok?: boolean; remove?: boolean }>;
  documents_ok?: string; method?: Method; method_for?: string; add?: { product: string; amount: string; cases: string; account: string };
}
export interface SendResult { claim_id: string; claim_number: string; sent: boolean; invoice?: string; to?: string; note: string }

export const billBackRequests = {
  list: () => api.get<RequestsData>(`${base}/requests`),
  accounts: () => api.get<{ accounts: { id: string; name: string }[] }>(`${base}/requests/accounts`),
  suppliers: () => api.get<{ suppliers: string[] }>(`${base}/requests/suppliers`),
  saveSettings: (body: RequestSettings) => api.put(`${base}/requests/settings`, { read_email: body.read_email, send_on: body.send_on, qb_account_id: body.qb_account_id || null }),
  type: (text: string, source_ref: string) => api.post<BillBackRequest>(`${base}/requests`, { text, source_ref }),
  review: (id: string, body: RequestReview) => api.post<BillBackRequest>(`${base}/requests/${id}/review`, body),
  addFile: (id: string, file: File, kind: DocumentKind) => { const form = new FormData(); form.append('file', file); form.append('kind', kind); return api.upload<BillBackRequest>(`${base}/requests/${id}/files`, form); },
  setKind: (id: string, document: string, kind: DocumentKind) => api.put<BillBackRequest>(`${base}/requests/${id}/files/${document}`, { kind }),
  setGoesTo: (id: string, document: string, goes_to: string) => api.put<BillBackRequest>(`${base}/requests/${id}/files/${document}`, { goes_to }),
  openFile: (id: string, document: string) => api.download(`${base}/requests/${id}/files/${document}`),
  ask: (id: string, supplier: string, to: string) => api.post<BillBackRequest>(`${base}/requests/${id}/ask-documents`, { supplier, ...(to ? { to } : {}) }),
  approve: (id: string, supplier: string, total: string, send_to: string | null) => api.post<SendResult>(`${base}/requests/${id}/approve`, { supplier, total, send_to }),
  cancel: (id: string) => api.post(`${base}/requests/${id}/cancel`, {}),
  gather: () => api.post(`/api/sales-ops/order-entry/collect`, {}),
};

export const billBacks = {
  list: () => api.get<{ claims: Claim[]; owed: string; late: number; unclaimed: number; can_edit: boolean; can_settle: boolean }>(base),
  ready: () => api.get<{ ready: Ready[]; sales_read: boolean; can_edit: boolean }>(`${base}/ready`),
  setSupplier: (promotion_id: string, supplier_ref: string) => api.post(`${base}/ready/supplier`, { promotion_id, supplier_ref }),
  suppliers: () => api.get<{ suppliers: Supplier[]; quickbooks_read: boolean; can_edit: boolean }>(`${base}/suppliers`),
  saveSuppliers: (supplier_refs: string[], set: Arrangement) => api.put<{ saved: number }>(`${base}/suppliers`, { supplier_refs, ...set }),
  paste: (text: string, save: boolean) => api.post<PastedSuppliers>(`${base}/suppliers/paste`, { text, save }),
  create: (body: { promotion_id: string } | { supplier_ref: string; brand: string; title: string; start_date: string; end_date: string }) => api.post<Claim>(`${base}/claims`, body),
  read: (id: string) => api.get<FullClaim>(`${base}/claims/${id}`),
  payments: (id: string) => api.get<{ matches: Match[] }>(`${base}/claims/${id}/payments`),
  sent: (id: string, sent_on: string) => api.post<{ expected_by: string }>(`${base}/claims/${id}/sent`, { sent_on }),
  reply: (id: string, answer: 'approved' | 'disputed', approved_amount: string, note: string) =>
    api.post(`${base}/claims/${id}/reply`, { answer, note, ...(answer === 'approved' && approved_amount ? { approved_amount } : {}) }),
  pay: (id: string, body: { method: Method; amount: string; reference: string; received_on: string; final: boolean; quickbooks_id?: string }) =>
    api.post<{ status: ClaimStatus }>(`${base}/claims/${id}/payment`, body),
  send: (id: string, total: string, send_to: string) => api.post<SendResult>(`${base}/claims/${id}/send`, { total, send_to }),
  remind: (id: string) => api.post(`${base}/claims/${id}/reminder`, {}),
  close: (id: string, reason: string) => api.post(`${base}/claims/${id}/close`, { reason }),
  cancel: (id: string, reason: string) => api.post(`${base}/claims/${id}/cancel`, { reason }),
};

export const PROOF: Record<Proof, string> = { account_list: 'List of accounts', invoice_list: 'List of invoices', photos: 'Photos', signed_form: 'Signed form' };
export const money = (value: string | null | undefined) => (value == null ? '—' : `$${Number(value).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`);
export const paysText = (a: Arrangement) => {
  if (!a.pays_basis || !a.pays_rate) return null;
  return a.pays_basis === 'per_case' ? `$${a.pays_rate} per case` : a.pays_basis === 'percent_of_sales' ? `${a.pays_rate}% of sales` : `${a.pays_rate}% of the promotion`;
};
export const errorText = (error: unknown) => (error instanceof Error ? error.message : 'Something went wrong; nothing was changed.');
export const today = () => { const d = new Date(); return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10); };
/** Quoted for Excel; a leading = + - @ in text cannot run as a formula. */
export const proofCsv = (claim: FullClaim) => {
  const text = (v: string) => `"${(/^[=+\-@\t\r]/.test(v) ? `'${v}` : v).replace(/"/g, '""')}"`;
  return [`Invoice,Date,Account,Product,Cases,${claim.evidence[0]?.amount ? 'Bill back amount' : 'Net sales'}`, ...claim.evidence.map((l) => [text(l.invoice), l.date, text(l.account), text(l.product), l.cases, l.amount ?? l.net_sales].join(','))].join('\r\n');
};
