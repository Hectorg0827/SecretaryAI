/** Pricing Desk and Rate Changes API. Money travels as text so no cent is lost. */
import { api } from './api';

const desk = '/api/pricing-desk';
const rates = '/api/rate-changes';

export type TaxClass = 'still_wine' | 'sparkling_wine' | 'carbonated_wine' | 'cider' | 'beer' | 'spirits' | 'non_alcoholic';
export const TAX_CLASSES: Record<TaxClass, string> = {
  still_wine: 'Wine', sparkling_wine: 'Sparkling wine', carbonated_wine: 'Carbonated wine', cider: 'Cider',
  beer: 'Beer', spirits: 'Spirits', non_alcoholic: 'Non-alcoholic',
};

export interface CardFields {
  name?: string | null; brand?: string | null; supplier_ref?: string | null; tax_class?: TaxClass | null; abv_pct?: string | null;
  bottle_ml?: string | null; bottles_per_case?: number | null; origin_country?: string | null; trade_agreement?: boolean;
  fob_per_case?: string | null; freight_per_case?: string | null; other_cost_per_case?: string | null; shipment_cases?: string | null;
  sell_price_per_case?: string | null; qb_unit?: 'case' | 'bottle';
}
export interface CostLine { component: string; label: string; amount: string; how: string; source_url: string | null }
export interface Cost { complete: boolean; missing_details: string[]; rates_needed: { what: string }[]; lines: CostLine[]; total_per_case: string | null; notes: string[] }
export interface Product extends CardFields {
  sku: string; name: string; missing: string[]; price: string | null; price_approved: boolean; has_approved_price: boolean;
  qb_item_id: string | null; qb_sync_state: 'not_linked' | 'in_sync' | 'to_quickbooks' | 'conflict' | 'failed'; qb_sync_note: string;
  cost?: Cost; margin_pct?: string | null;
}
export interface RateNeeded { rule_key: string; jurisdiction: string; category: string; what: string; reason: string; products: number }
export interface ProductList { products: Product[]; state: string; rates_needed: RateNeeded[]; can_edit: boolean; sees_costs: boolean }

export interface ImportRow extends CardFields {
  sku: string; name: string; status: 'new' | 'changed' | 'same'; changes: { field: string; from: string | number | null; to: string | number | null }[];
  guessed: Record<string, string>; missing: string[]; qb_item_id?: string;
}
export interface ImportPreview {
  rows: ImportRow[]; skipped: { row: number; reason: string }[]; columns: Record<string, string>;
  summary: { new: number; changed: number; same: number; skipped: number; ready: number; incomplete: number };
}
export const IMPORT_FIELDS = ['sku', 'name', 'brand', 'supplier_ref', 'tax_class', 'abv_pct', 'bottle_ml', 'bottles_per_case', 'origin_country',
  'fob_per_case', 'freight_per_case', 'sell_price_per_case', 'qb_item_id'] as const;

export interface DeskSettings {
  default_freight_per_case?: string | null; default_other_per_case?: string | null; default_shipment_cases?: string | null; target_margin_pct?: string | null;
  posting_states: string[]; ny_posting_type: 'retail' | 'wholesale'; quickbooks_sync: boolean;
}
export interface SettingsResponse {
  settings: DeskSettings; can_edit: boolean; quickbooks_writing_available: boolean; quickbooks_writing_note: string;
  countries: { code: string; name: string }[];
}
export interface Rate {
  key: string; rule_key: string; title: string; jurisdiction: string; category: string; suggested_value: string; unit: string; source_url: string; note: string;
  state: 'confirmed' | 'recheck' | 'needs_confirmation'; confirmed_value: string | null; last_checked: string | null;
}
export interface Proposal {
  id: string; sku: string; name: string; package_label: string; market_code: string; channel: string; current_price: string | null; proposed_price: string;
  approved_price: string | null; current_cost?: string | null; new_cost?: string | null;
  options?: Partial<Record<'hold_price' | 'pass_through' | 'keep_margin' | 'target_margin', { price: string; margin_pct: string }>>;
  effective_from: string; posting_due_on: string | null; reason: string; status: 'proposed' | 'approved' | 'rejected';
  posting_state: 'not_required' | 'to_post' | 'posted' | 'mismatch'; posted_price: string | null; posted_reference: string; mine: boolean; rate_confirmed: boolean;
}
export interface PublishedRow { sku: string; name: string; approved_price: string; published_price: string | null; result: 'match' | 'different' | 'missing' | 'unclear'; difference?: string; why?: string }
export interface PublishedCheck {
  id?: string; source: string; source_label?: string; price_month: string; created_at?: string; results: PublishedRow[];
  summary: { match: number; different: number; missing: number; unclear: number; market: string };
}
export interface SyncResult {
  from_quickbooks: number; to_quickbooks: number; linked: number; conflicts: number; unchanged: number; sent: number; waiting: number;
  failed: { sku: string; why: string }[]; sending_on: boolean; sending_off_reason: string;
  conflict_rows: { sku: string; item_id?: string; why: string; ours: Side; theirs: Side | null }[];
}
interface Side { name: string; sku: string; price: string | null }

export interface Step { department: string; step_key: string; instruction: string; due_on: string; status: 'open' | 'done' | 'not_needed'; overdue: boolean; can_finish: boolean; note: string }
export interface RateChange {
  id: string; title: string; old_value: string | number | null; new_value: string | number; value_unit: string; effective_on: string; source_url: string; evidence: string;
  found_by: 'monthly_review' | 'person'; status: 'needs_confirmation' | 'confirmed' | 'dismissed' | 'completed'; steps: Step[];
  prices: { proposed: number; approved: number; to_post: number; posted: number };
}
export interface ReviewItem { title: string; value: string; unit: string; source_url: string; result: 'same' | 'changed' | 'check_by_hand'; why?: string; found_value?: string; urgent?: boolean }
export interface ReviewSummary { checked: number; same: number; changed: number; check_by_hand: number; notices: { topic: string; title: string; url: string; date: string }[]; notices_complete: boolean }
export interface Review { id: string; review_month: string; updated_at: string; results: ReviewItem[]; summary: ReviewSummary }

const form = (fields: Record<string, string | File>) => {
  const data = new FormData();
  Object.entries(fields).forEach(([key, value]) => data.append(key, value));
  return data;
};

export const pricingDesk = {
  products: (state: string) => api.get<ProductList>(`${desk}/products?state=${state}`),
  saveProduct: (body: CardFields & { sku: string }) => api.put<{ missing: string[] }>(`${desk}/products`, body),
  bulkEdit: (skus: string[], set: CardFields) => api.post<{ changed: number }>(`${desk}/products/bulk-edit`, { skus, set }),
  archive: (sku: string) => api.post(`${desk}/products/archive`, { sku }),
  importFile: (file: File) => api.upload<ImportPreview>(`${desk}/products/import/file`, form({ file })),
  importText: (text: string) => api.post<ImportPreview>(`${desk}/products/import/text`, { text }),
  importQuickBooks: () => api.post<ImportPreview>(`${desk}/products/import/quickbooks`, {}),
  importSave: (rows: Record<string, unknown>[]) => api.post<{ saved: number; kept_approved_price: string[] }>(`${desk}/products/import/save`, { rows }),
  template: () => api.get<{ filename: string; csv: string }>(`${desk}/products/template`),
  settings: () => api.get<SettingsResponse>(`${desk}/settings`),
  saveSettings: (body: DeskSettings) => api.put(`${desk}/settings`, body),
  rates: () => api.get<{ rates: Rate[]; read_on: string; can_confirm: boolean }>(`${desk}/rates`),
  confirmRates: (keys: string[]) => api.post<{ confirmed: number }>(`${desk}/rates/confirm`, { keys, checked_official_links: true }),
  proposals: () => api.get<{ proposals: Proposal[]; can_approve: boolean; can_post: boolean }>(`${desk}/proposals`),
  propose: (body: { sku: string; market_code: string; channel: string; price?: string; wanted_from: string; reason: string }) =>
    api.post<{ effective_from: string; posting_due_on: string | null; price: string }>(`${desk}/proposals`, body),
  approve: (id: string, price?: string) => api.post(`${desk}/proposals/${id}/approve`, price ? { price } : {}),
  reject: (id: string, reason: string) => api.post(`${desk}/proposals/${id}/reject`, { reason }),
  posted: (id: string, posted_price: string, reference: string) => api.post<{ matches: boolean }>(`${desk}/proposals/${id}/posted`, { posted_price, reference }),
  published: () => api.get<{ checks: PublishedCheck[]; sources: Record<string, string> }>(`${desk}/published`),
  publishedFile: (f: { source: string; market: string; price_month: string; label: string }, file: File) => api.upload<PublishedCheck>(`${desk}/published/file`, form({ ...f, file })),
  publishedText: (f: { source: string; market: string; price_month: string; label: string }, text: string) => api.post<PublishedCheck>(`${desk}/published/text`, { ...f, text }),
  publishedQuickBooks: () => api.post<PublishedCheck>(`${desk}/published/quickbooks`, {}),
  sync: () => api.post<SyncResult>(`${desk}/quickbooks/sync`, {}),
  settle: (sku: string, item_id: string, keep: 'lion_bi' | 'quickbooks') => api.post(`${desk}/quickbooks/settle`, { sku, item_id, keep }),
};

export const rateChanges = {
  list: () => api.get<{ changes: RateChange[]; can_confirm: boolean; can_report: boolean }>(rates),
  report: (body: { rate_key: string; new_value: string; effective_on: string; source_url: string; note: string }) =>
    api.post<{ proposed: number; products_incomplete: string[]; products_without_price: string[] }>(rates, body),
  confirm: (id: string, body: { effective_on?: string; new_value?: string }) => api.post<{ proposed: number }>(`${rates}/${id}/confirm`, { checked_official_link: true, ...body }),
  dismiss: (id: string, reason: string) => api.post(`${rates}/${id}/dismiss`, { reason }),
  stepDone: (id: string, department: string, step_key: string, note: string) => api.post(`${rates}/${id}/steps/done`, { department, step_key, note }),
  reviews: () => api.get<{ reviews: Review[]; can_run: boolean }>(`${rates}/reviews`),
  runReview: () => api.post<ReviewSummary>(`${rates}/reviews/run`, {}),
};

const UNITS: Record<string, string> = {
  USD_per_liter: 'per liter', USD_per_wine_gallon: 'per gallon', USD_per_proof_gallon: 'per proof gallon', USD_per_barrel: 'per barrel',
};
/** "12.5%" or "$1.07 per gallon". */
export const showRate = (value: string | number | null, unit: string) => {
  if (value === null) return 'none confirmed';
  const plain = String(value).includes('.') ? String(value).replace(/0+$/, '').replace(/\.$/, '') : String(value);
  return unit === 'percent_of_value' ? `${plain}%` : `$${plain} ${UNITS[unit] ?? ''}`.trim();
};
export const usd = (value: string | null | undefined) => (value == null ? '—' : `$${Number(value).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`);
export const errorText = (error: unknown) => (error instanceof Error ? error.message : 'Something went wrong; nothing was changed.');
export const todayIso = () => { const d = new Date(); return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10); };
