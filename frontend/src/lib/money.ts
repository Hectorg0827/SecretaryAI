import { useCallback } from 'react';
import { useSearchParams } from 'react-router-dom';
import { api } from './api';
import { signedIn } from './dig';
import { readViewCache, writeViewCache } from './viewCache';

/**
 * The Finance details panel. Where it is lives in the address (?money=…), so
 * Back closes one level and a link opens the same place.
 */
export const MARGIN_KINDS = ['brand', 'sku', 'account', 'rep', 'territory'] as const;
export type MarginKind = (typeof MARGIN_KINDS)[number];
const STEPS = {
  owed: ['show', 'customer', 'invoice'],
  bills: ['show', 'vendor', 'bill'],
  cash: ['part', 'week', 'order'],
  margin: MARGIN_KINDS,
} as const;
export type MoneyView = keyof typeof STEPS;
export interface MoneyStep { kind: string; key: string }
export interface MoneyPlace {
  view: MoneyView; steps: MoneyStep[];
  /** Only for margin: the dates, and how the last level is grouped. */
  start?: string; end?: string; by?: MarginKind;
  /** A currency typed on the page, when it is not the company's own. */
  currency?: string;
}

const isDay = (v?: string): v is string => /^\d{4}-\d{2}-\d{2}$/.test(v ?? '');
const safe = (v: string) => encodeURIComponent(v).replace(/~/g, '%7E');
export const isMarginKind = (v: string): v is MarginKind => (MARGIN_KINDS as readonly string[]).includes(v);

export function writeMoney({ view, steps, start, end, by, currency }: MoneyPlace): string {
  return [view, ...(start && end ? [`dates=${start}..${end}`] : []), ...(currency ? [`cur=${currency}`] : []),
    ...steps.map((s) => `${s.kind}=${safe(s.key)}`), ...(by ? [`by=${by}`] : [])].join('~');
}

export function readMoney(text: string | null): MoneyPlace | null {
  const [view, ...rest] = (text ?? '').split('~');
  if (!Object.prototype.hasOwnProperty.call(STEPS, view)) return null;
  const place: MoneyPlace = { view: view as MoneyView, steps: [] };
  for (const part of rest) {
    const cut = part.indexOf('='), kind = part.slice(0, cut), value = part.slice(cut + 1);
    if (kind === 'dates') { const [a, b] = value.split('..'); if (isDay(a) && isDay(b)) { place.start = a; place.end = b; } }
    else if (kind === 'cur') { if (/^[A-Z]{3}$/.test(value)) place.currency = value; }
    else if (kind === 'by') { if (isMarginKind(value)) place.by = value; }
    else if ((STEPS[place.view] as readonly string[]).includes(kind)) { try { place.steps.push({ kind, key: decodeURIComponent(value) }); } catch { return null; } }
  }
  return place.view === 'margin' && !place.start ? null : place;
}

function put(params: URLSearchParams, place: MoneyPlace | null): URLSearchParams {
  const out = new URLSearchParams(params);
  out.delete('see'); // one panel at a time
  if (place) out.set('money', writeMoney(place)); else out.delete('money');
  return out;
}
/** For a link: the same page, with its period and filters, and the panel open. */
export const moneyLink = (place: MoneyPlace): string => `?${put(new URLSearchParams(window.location.search), place)}`;

export function useMoney(): { place: MoneyPlace | null; open: (place: MoneyPlace) => void; close: () => void } {
  const [params, setParams] = useSearchParams();
  const go = useCallback((place: MoneyPlace | null) => setParams((old) => put(old, place)), [setParams]);
  return { place: readMoney(params.get('money')), open: go, close: useCallback(() => go(null), [go]) };
}

// ── what the server sends. Amounts are exact decimal text. ────────────────────

export interface OwedInvoice { id: string; number: string | null; customer_id: string; customer_name: string; date: string | null; due_date: string | null; total: string; balance: string; bucket: string; days_late: number }
export interface PrintedLine { name: string; detail: string; quantity: string | null; unit_price: string | null; amount: string | null }
export interface OpenBill { source_bill_id: string; doc_number: string | null; vendor_id: string; vendor_name: string; date: string | null; due_date: string | null; total: string; balance: string; days_overdue: number; bucket: string; due_this_week: boolean; lines: PrintedLine[] }
export interface CashEntry { type: 'invoice' | 'bill' | 'purchase_order'; id: string; number: string | null; party_id: string; name: string; due_date: string | null; expected: string | null; balance: string; weeks: { week: number; amount: string }[]; basis?: string; lines?: PrintedLine[] }
export interface CashWeek { week: number; week_start: string; week_end: string; opening: string; collections: string; bills: string; purchase_orders: string; closing: string; below_threshold: boolean }
export interface LeftOut { type: string; id: string; name: string; amount: string; reason?: string; days_overdue?: number }
export interface MarginRow { key: string; label: string; net_revenue: string; gross_margin: string; gross_margin_pct: string | null; cost_coverage_pct: string | null }

interface Common { report_status: string; currency: string; as_of?: string; source_system?: string; exceptions?: string[] }
export interface OwedData extends Common { invoices: OwedInvoice[] }
export interface BillsData extends Common { bills: OpenBill[]; vendors: { vendor_id: string; vendor_name: string; credits_available: string }[] }
export interface CashData extends Common {
  opening_cash: string | null; bank_accounts: { name: string; balance: string }[]; weeks: CashWeek[]; entries: CashEntry[];
  doubtful_receivables_excluded: LeftOut[]; unscheduled: LeftOut[];
}
export interface MarginData extends Common { rows: MarginRow[]; totals: Omit<MarginRow, 'key' | 'label'>; within?: { dimension: string; key: string; label: string }[] }
export type MoneyData = OwedData | BillsData | CashData | MarginData;

const marginChoice = (steps: MoneyStep[]): MarginKind => {
  const next: Record<string, MarginKind[]> = { brand: ['sku', 'account'], sku: ['account', 'rep'], account: ['sku', 'brand'], rep: ['account', 'sku'], territory: ['account', 'sku'] };
  const last = steps[steps.length - 1];
  return (last ? [...next[last.kind], ...MARGIN_KINDS] : ['brand' as const]).find((k) => !steps.some((s) => s.kind === k)) ?? 'sku';
};
export const marginBy = (place: MoneyPlace): MarginKind => place.by ?? marginChoice(place.steps);

export function moneyPath(place: MoneyPlace): string {
  const base = '/api/finance/planning';
  const q = new URLSearchParams(place.currency ? { currency: place.currency } : {});
  if (place.view !== 'margin') {
    q.set('detail', 'true');
    return `${base}/${{ owed: 'ar/collections', bills: 'ap', cash: 'cash-forecast' }[place.view]}?${q}`;
  }
  q.set('start', place.start!); q.set('end', place.end!); q.set('dimension', marginBy(place));
  place.steps.forEach((s) => q.append('within', `${s.kind}:${s.key}`));
  return `${base}/margins?${q}`;
}

const LIST: Record<MoneyView, string> = { owed: 'invoices', bills: 'bills', cash: 'entries', margin: 'rows' };
export async function readMoneyData(place: MoneyPlace, fresh = false): Promise<MoneyData> {
  const path = moneyPath(place), key = `money:${path}`;
  const kept = fresh ? null : readViewCache<MoneyData>(key);
  if (kept) return kept;
  const who = signedIn();
  const data = await api.get<MoneyData>(path);
  if (signedIn() !== who) throw new Error('The sign-in changed');
  if (data?.report_status === 'unavailable' && !data.currency) return data;
  if (!Array.isArray((data as unknown as Record<string, unknown>)?.[LIST[place.view]])) throw new Error('The records came back incomplete');
  writeViewCache(key, data);
  return data;
}

// ── exact text arithmetic ────────────────────────────────────────────────────

/** "-1234.5" to whole cents, without float math. */
export function toCents(text: string): bigint {
  const [whole, part = ''] = text.replace('-', '').split('.');
  const cents = BigInt(whole || '0') * 100n + BigInt((part + '00').slice(0, 2));
  return text.startsWith('-') ? -cents : cents;
}
export const addUp = (amounts: string[]): bigint => amounts.reduce((sum, a) => sum + toCents(a), 0n);

export function moneyText(amount: string | bigint, currency: string, lang: string): string {
  const cents = typeof amount === 'bigint' ? amount : toCents(amount);
  const size = cents < 0n ? -cents : cents;
  const locale = lang === 'es' ? 'es-419' : 'en-US';
  const mark = (1.1).toLocaleString(locale)[1];
  return `${cents < 0n ? '−' : ''}${currency === 'USD' ? '$' : `${currency} `}${(size / 100n).toLocaleString(locale)}${mark}${String(size % 100n).padStart(2, '0')}`;
}

/** Which invoices or bills a "show" step means: late, open, due this week, an age, or due between two dates. */
export function inShow(show: string, row: { due_date: string | null; bucket: string; late: number; due_this_week?: boolean }): boolean {
  if (show === 'late') return row.late > 0;
  if (show === 'week') return Boolean(row.due_this_week);
  if (show.includes('..')) { const [a, b] = show.split('..'); return row.due_date !== null && a <= row.due_date && row.due_date <= b; }
  return show === 'open' || row.bucket === show;
}
