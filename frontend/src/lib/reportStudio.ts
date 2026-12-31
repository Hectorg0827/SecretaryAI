/** Report Studio. The server decides what a person may see; this only asks. */
import { api } from './api';
import type { Lang } from './i18n';

export interface Definition { report: string; group_by: string; columns: string[]; start: string | null; end: string | null }
export interface Offer { report: string; groups: string[]; columns: string[]; dated: boolean; own_customers: number | null }
export type Words = Record<string, string>;
export interface Catalog { reports: Offer[]; labels: Record<Lang, Words>; can_manage: boolean }
export type Cell = string | number | null;
export interface ReportResult {
  report: string; columns: string[]; rows: Cell[][]; total: Cell[] | null; currency: string | null;
  start: string | null; end: string | null; notes: { code: string; count: number }[]; own_customers: boolean; read_at: string;
}
export interface Saved { id: string; name: string; definition: Definition }
export interface Person { id: string; name: string; role: string; can_have: string[]; reports: string[]; job_changed: boolean }
export type FileKind = 'xlsx' | 'pdf' | 'csv';

/** Empty dates are left out: the server refuses dates on "as of now" reports. */
const clean = (d: Definition) => ({ ...d, start: d.start || null, end: d.end || null });

export const studio = {
  catalog: () => api.get<Catalog>('/api/report-studio/catalog'),
  run: (d: Definition) => api.post<ReportResult>('/api/report-studio/run', clean(d)),
  file: (definition: Definition, format: FileKind, lang: Lang, name: string) =>
    api.post<{ filename: string; mime: string; content_base64: string }>('/api/report-studio/export',
      { definition: clean(definition), format, lang, name: name.trim() || null }),
  saved: () => api.get<{ reports: Saved[] }>('/api/report-studio/saved'),
  save: (name: string, d: Definition) => api.post<{ id: string }>('/api/report-studio/saved', { name, definition: clean(d) }),
  update: (id: string, name: string, d: Definition) => api.put<{ id: string }>(`/api/report-studio/saved/${id}`, { name, definition: clean(d) }),
  remove: (id: string) => api.delete(`/api/report-studio/saved/${id}`),
  people: () => api.get<{ reports: string[]; people: Person[] }>('/api/report-studio/access'),
  choose: (id: string, reports: string[]) => api.put<Person>(`/api/report-studio/access/${id}`, { reports }),
};

const TEXT = new Set(['sku', 'brand', 'reorder_status']);
const PERCENT = new Set(['change_pct', 'margin_pct']);
const COUNT = new Set(['orders', 'prior_orders', 'lines_without_cost', 'items_without_value', 'on_hand', 'reorder_point', 'sold_30_days', 'days_left']);
export const kindOf = (column: string): 'text' | 'percent' | 'count' | 'money' =>
  TEXT.has(column) ? 'text' : PERCENT.has(column) ? 'percent' : COUNT.has(column) ? 'count' : 'money';

/** One item at a time only: adding these up for a brand or supplier means nothing. */
export const columnsFor = (offer: Offer, group: string): string[] =>
  offer.report === 'stock_value' && group !== 'item' ? offer.columns.filter((c) => !['on_hand', 'unit_cost', 'sku'].includes(c)) : offer.columns;

const FIRST: Record<string, string[]> = {
  sales: ['net_sales', 'prior_sales', 'change', 'orders'],
  profit: ['product_sales', 'cost', 'profit', 'margin_pct'],
  stock_value: ['stock_value', 'items_without_value'],
};

export function firstDraft(offer: Offer, dates: [string, string]): Definition {
  const group = offer.groups[0];
  const all = columnsFor(offer, group);
  return { report: offer.report, group_by: group, columns: (FIRST[offer.report] ?? all).filter((c) => all.includes(c)).slice(0, 8),
    start: offer.dated ? dates[0] : null, end: offer.dated ? dates[1] : null };
}
