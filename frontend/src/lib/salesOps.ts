/**
 * Sales Desk API client (backend: /api/sales-ops). Money arrives as exact
 * decimal strings and is displayed as-is; it is never converted to a float.
 */
import { api } from './api';

export type CheckStatus = 'ok' | 'problem' | 'unknown';

export interface Scorecard {
  rep_key: string; rep_label: string; revenue: string; cases: string | null;
  accounts_ordering: number; revenue_per_account: string | null; new_accounts: number;
  reactivations: number;
  /** Left out by the server for sales reps. */
  gross_margin?: string | null; gross_margin_pct?: string | null;
  margin_cost_coverage_pct?: string | null; margin_complete?: boolean;
  by_territory: { territory: string; revenue: string }[]; by_state: { state: string; revenue: string }[];
}
export interface ScorecardResponse { scorecards: Scorecard[]; basis: Record<string, string>; quality: Record<string, unknown> }
export interface SalesRow {
  key: string; label: string; revenue: string; qty: string | null; accounts: number; invoices: number;
  share_pct: string | null; gross_margin?: string | null; gross_margin_pct?: string | null;
}
export interface SalesResponse { rows: SalesRow[]; total_revenue: string; group_by: string }

export interface Contest {
  id: string; name: string; metric: string; period_start: string; period_end: string;
  brands: string[]; participants: string[]; payout_rule: Record<string, unknown>; status: string;
}
export interface LeaderRow { rep_key: string; rep_label: string; rank: number; value: string | null; value_complete: boolean }
export interface Payout {
  id: string; participant: string; amount: string; basis: string; status: string;
  requested_by: string; approved_by: string | null;
}

export interface QueueLine { sku: string; description?: string; qty: string; unit_price: string | null; parsed_unverified?: boolean }
export interface CheckResult { status: CheckStatus; label: string; message: string; [k: string]: unknown }
export interface OrderCheck {
  verdict: CheckStatus; verdict_label: string; customer_license: CheckResult;
  lines: { sku: string; qty: string; checks: Record<string, CheckResult> }[];
}
/** Market / channel an order was sold into. Must match the backend CHANNELS. */
export const ORDER_CHANNELS = ['on_premise', 'off_premise', 'retail_chain', 'ecommerce', 'export', 'other'] as const;
export type OrderChannel = typeof ORDER_CHANNELS[number];
export interface ChannelRow {
  channel: OrderChannel | 'unassigned'; orders: number; value: string; cases: string; lines: number;
  unpriced_lines: number; value_complete: boolean; share_pct: string | null;
}
export interface ChannelSummary {
  channels: ChannelRow[]; total_value: string; total_orders: number; value_complete: boolean;
  excluded_orders: number; basis: string; scope: string; as_of: string;
}
export interface QueueOrder {
  id: string; source: string; source_ref: string; account_ref: string; account_name: string;
  channel?: OrderChannel | null;
  ship_state: string; requested_date: string | null; delivery_date: string | null; status: string;
  hold_reason: string; lines: QueueLine[]; raw_excerpt: string; intake_warnings: string[];
  check_result: OrderCheck | null; match_result?: OrderMatch | null;
}

// ── Order entry ──
export type MatchStatus = 'matched' | 'assumed' | 'unclear';
export interface MatchLine {
  n: number; asked: string; removed?: boolean; status: MatchStatus; note: string; item_id: string; item_name: string; sku: string;
  qty: string | null; unit: string; their_price: string | null; our_price: string | null; price: string | null;
  price_status: 'ok' | 'differs' | 'missing'; amount: string | null; issues: string[];
  candidates: { item_id: string; name: string; sku: string; price: string | null }[];
}
export interface OrderMatch {
  customer: { status: MatchStatus; customer_id: string; name: string; address: string; phone?: string; email?: string; asked: string; note: string;
    candidates: { customer_id: string; name: string; address: string }[] };
  lines: MatchLine[]; problems: string[]; ready: boolean; total: string; repeat?: string; incomplete?: string;
}
export type FieldOrderRoute = 'queue' | 'email' | 'quickbooks';
export interface EntryOrder extends QueueOrder {
  asked?: { field_dispatch?: { mode: FieldOrderRoute; recipient?: string }; picked?: boolean } | null;
  /** The sales rep this customer is assigned to. Only for order entry. */
  customer_rep?: string;
  match_result: OrderMatch | null; po_number: string; notes: string; created_at: string; assigned_rep_id: string | null;
  entry_state: string; entry_note?: string; check_back: 'none' | 'asked' | 'confirmed' | 'changed'; check_back_note: string;
}
export interface EntrySettingsData { collect_on: boolean; collect_times: string[]; send_desk_orders: boolean; send_rep_orders: boolean; field_order_route?: FieldOrderRoute; field_order_email?: string }
export interface OrderEntryData {
  orders: EntryOrder[]; can_enter: boolean; can_edit_settings: boolean; next_collection: string | null; last_collected_at: string | null;
  settings?: EntrySettingsData; quickbooks?: { desk: { on: boolean; why: string }; rep: { on: boolean; why: string } };
  entered?: { id: string; account_name: string; entry_state: string; entry_note: string; entered_at: string; qb_estimate_number: string | null;
    match_result: OrderMatch | null }[]; last_error?: string;
  last_result?: { new: number; matched: number; ready: number; email: string; at: string } | null;
}
export interface LineChoice { item_id?: string; qty?: string; price?: string; ok?: boolean; remove?: boolean }
export interface OrderChoices { customer_id?: string; customer_ok?: boolean; not_repeat?: boolean; complete_ok?: boolean; lines?: Record<string, LineChoice>; add_item?: { item_id: string; qty: string } }
/** What an order for one customer starts from. ``products`` is null when QuickBooks could not be read. */
export interface PastProduct { item_id: string; name: string; sku: string; last_qty: string; last_day: string; times: number }
export interface OrderStart {
  customer: { id: string; name: string; address: string; phone: string; email: string };
  products: PastProduct[] | null; last_order: { day: string; lines: { item_id: string; qty: string }[] } | null;
}

export interface RouteStop { order_id: string; account_name: string; sequence: number; leg_km: string }
export interface DeliveryPlan { delivery_date: string; zone: string; stops: RouteStop[]; unrouted: { order_id: string; reason: string }[]; total_km: string; caveat: string }

export interface ReturnsAnalytics {
  by_sku: { sku: string; returns: number; cases: string; credit: string; return_rate_pct: string | null; top_lot: string | null }[];
  by_account: { account_ref: string; account_name: string; returns: number; cases: string; return_rate_pct: string | null }[];
  by_reason: { reason: string; returns: number; cases: string }[];
  flags: { type: string; sku?: string; account_ref?: string; why: string }[];
  basis: string;
}
export interface DormantAccount { account_id: string; account_name: string; last_order: string; days_since_order: number; usual_cycle_days: number | null }
export interface AccountExplain {
  explanation: { account_name: string; dropped: boolean; change_pct: string | null;
    recent: { revenue: string; orders: number }; prior: { revenue: string; orders: number };
    reasons: { code: string; text: string }[] };
  suggestions: { win_back: { brand: string; text: string }[]; upsell: { brand: string; text: string }[] };
}

const q = (params: Record<string, string>) => new URLSearchParams(params).toString();
const base = '/api/sales-ops';

export const salesOps = {
  scorecards: (start: string, end: string) => api.get<ScorecardResponse>(`${base}/reports/scorecards?${q({ start, end })}`),
  sales: (start: string, end: string, group_by: string) => api.get<SalesResponse>(`${base}/reports/sales?${q({ start, end, group_by })}`),
  contests: () => api.get<{ contests: Contest[] }>(`${base}/contests`),
  createContest: (body: unknown) => api.post<Contest>(`${base}/contests`, body),
  leaderboard: (id: string) => api.get<{ rows: LeaderRow[]; complete: boolean; as_of?: string }>(`${base}/contests/${id}/leaderboard`),
  proposePayouts: (id: string) => api.post<{ status: string; total: string }>(`${base}/contests/${id}/payouts/propose`, {}),
  payouts: (id: string) => api.get<{ payouts: Payout[] }>(`${base}/contests/${id}/payouts`),
  decidePayout: (id: string, pid: string, decision: 'approve' | 'reject') =>
    api.post<Payout>(`${base}/contests/${id}/payouts/${pid}/decision`, { decision }),
  orders: (status?: string) => api.get<{ orders: QueueOrder[]; counts: Record<string, number> }>(`${base}/orders${status ? `?${q({ status })}` : ''}`),
  addOrder: (body: unknown) => api.post<QueueOrder>(`${base}/orders`, body),
  entry: () => api.get<OrderEntryData>(`${base}/order-entry`),
  saveEntrySettings: (body: EntrySettingsData) => api.put<unknown>(`${base}/order-entry/settings`, body),
  collectOrders: () => api.post<{ started: boolean; at: string }>(`${base}/order-entry/collect`, {}),
  reviewOrder: (id: string, body: OrderChoices) => api.post<EntryOrder>(`${base}/order-entry/${id}/review`, body),
  enterOrder: (id: string, total: string) => api.post<{ qb_estimate_number: string }>(`${base}/order-entry/${id}/enter`, { total }),
  enteredByHand: (id: string) => api.post<EntryOrder>(`${base}/order-entry/${id}/by-hand`, {}),
  requestOrder: (body: { text: string; source_ref: string; source: 'phone'; requested_date: string | null; choices: OrderChoices; send: boolean }) =>
    api.post<{ sent: boolean; duplicate?: boolean; match: OrderMatch }>(`${base}/order-entry/request`, body),
  orderCustomer: (id: string) => api.get<OrderStart>(`${base}/order-entry/customers/${encodeURIComponent(id)}`),
  sendPicked: (body: { customer_id: string; items: { item_id: string; qty: string }[]; note: string; source_ref: string; source: 'rep' | 'phone'; requested_date: string | null }) =>
    api.post<{ sent: boolean; duplicate?: boolean; match: OrderMatch }>(`${base}/order-entry/request`, { ...body, send: true }),
  orderSheet: () => api.download(`${base}/order-entry/sheet.xlsx`),
  confirmOrder: (id: string, body: unknown) => api.post<QueueOrder>(`${base}/orders/${id}/confirm`, body),
  checkOrder: (id: string) => api.post<QueueOrder>(`${base}/orders/${id}/check`, {}),
  setChannel: (id: string, channel: OrderChannel | null) => api.post<QueueOrder>(`${base}/orders/${id}/channel`, { channel }),
  byChannel: () => api.get<ChannelSummary>(`${base}/orders/by-channel`),
  setStatus: (id: string, body: Record<string, unknown>) => api.post<QueueOrder>(`${base}/orders/${id}/status`, body),
  plan: (date: string) => api.get<{ plans: DeliveryPlan[]; geocoder_enabled: boolean }>(`${base}/delivery/plan?${q({ date })}`),
  savePlan: (date: string, zone: string) => api.post<{ orders_scheduled: number }>(`${base}/delivery/plan/${date}/save`, { zone }),
  returnsAnalytics: () => api.get<ReturnsAnalytics>(`${base}/service/returns/analytics`),
  logReturn: (body: { return_ref: string; account_ref: string; account_name: string; sku: string; lot_code: string; cases: string; credit_amount: string | null; reason: string; return_date: string }) =>
    api.post<{ reason_code: string }>(`${base}/service/returns`, body),
  whereIsMyOrder: (text: string) => api.get<{ found: boolean; answer: string }>(`${base}/service/where-is-my-order?${q({ q: text })}`),
  raiseIssue: (body: unknown) => api.post<{ status: string; draft: { subject: string; body: string } }>(`${base}/service/issues`, body),
  dormant: () => api.get<{ dormant: DormantAccount[] }>(`${base}/accounts/dormant`),
  explain: (id: string) => api.get<AccountExplain>(`${base}/accounts/${encodeURIComponent(id)}/explain`),
  followUp: (id: string, to_email: string) => api.post<{ status: string }>(`${base}/accounts/${encodeURIComponent(id)}/follow-up-draft`, { to_email }),
};

export function checkBadge(status: CheckStatus): { text: string; className: string } {
  if (status === 'ok') return { text: 'OK', className: 'bg-emerald-50 text-emerald-700' };
  if (status === 'problem') return { text: 'Problem', className: 'bg-red-50 text-red-700' };
  // Missing records are never shown as OK.
  return { text: 'unknown — verify', className: 'bg-amber-50 text-amber-800' };
}
