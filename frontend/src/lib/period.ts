import { useCallback, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { formatDate, tl, type Lang } from './i18n';
import { localIsoDate } from './localDate';

/** One list of periods for every screen. Ids match the Sales report, so links carry over. */
export type PeriodId = 'mtd' | 'last_month' | 'next_month' | 'qtd' | 'last_quarter' | 'ytd' | 'last_year' | '30d' | '90d' | 'last_12m' | 'custom';
export interface Period { id: PeriodId; start: string; end: string }

export const PAST: readonly PeriodId[] = ['mtd', 'last_month', 'qtd', 'last_quarter', 'ytd', 'last_year', '30d', '90d', 'last_12m', 'custom'];
export const LONGEST_DAYS = 366;

const iso = (d: Date) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
const isDate = (v: unknown): v is string => typeof v === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(v)
  && !Number.isNaN(Date.parse(v)) && new Date(v).toISOString().slice(0, 10) === v; // February 30 is not a date
const daysIn = (start: string, end: string) => Math.round((Date.parse(end) - Date.parse(start)) / 86_400_000) + 1;

export function periodName(id: PeriodId): string {
  const names: Record<PeriodId, [string, string]> = {
    mtd: ['This month', 'Este mes'], last_month: ['Last month', 'El mes pasado'], next_month: ['Next month', 'El mes que viene'],
    qtd: ['This quarter', 'Este trimestre'], last_quarter: ['Last quarter', 'El trimestre pasado'],
    ytd: ['This year', 'Este año'], last_year: ['Last year', 'El año pasado'], '30d': ['Last 30 days', 'Últimos 30 días'],
    '90d': ['Last 90 days', 'Últimos 90 días'], last_12m: ['Last 12 months', 'Últimos 12 meses'], custom: ['Choose dates', 'Elegir fechas'],
  };
  return tl(...names[id]);
}

/** Calendar days of a named period. Today is the person's own, never ahead of the server's. */
export function rangeOf(id: Exclude<PeriodId, 'custom'>, now = new Date()): [string, string] {
  const today = localIsoDate(now);
  const [y, month, d] = today.split('-').map(Number);
  const m = month - 1, q = Math.floor(m / 3) * 3;
  const back = (days: number) => iso(new Date(y, m, d - days));
  switch (id) {
    case 'mtd': return [iso(new Date(y, m, 1)), today];
    case 'last_month': return [iso(new Date(y, m - 1, 1)), iso(new Date(y, m, 0))];
    case 'next_month': return [iso(new Date(y, m + 1, 1)), iso(new Date(y, m + 2, 0))];
    case 'qtd': return [iso(new Date(y, q, 1)), today];
    case 'last_quarter': return [iso(new Date(y, q - 3, 1)), iso(new Date(y, q, 0))];
    case 'ytd': return [iso(new Date(y, 0, 1)), today];
    case 'last_year': return [iso(new Date(y - 1, 0, 1)), iso(new Date(y - 1, 12, 0))];
    case '30d': return [back(29), today];
    case '90d': return [back(89), today];
    case 'last_12m': return [back(364), today];
  }
}

/** Why these dates cannot be used, or null. */
export function periodProblem({ start, end }: { start: string; end: string }, now = new Date()): string | null {
  if (!isDate(start) || !isDate(end)) return tl('Choose both dates.', 'Elija las dos fechas.');
  if (end < start) return tl('The first date is after the last one.', 'La primera fecha es posterior a la última.');
  if (end > localIsoDate(now)) return tl('Choose dates up to today.', 'Elija fechas hasta hoy.');
  if (daysIn(start, end) > LONGEST_DAYS) return tl('Choose one year at most.', 'Elija un año como máximo.');
  return null;
}

/** The address for the same period in the Sales report, Finance or Sales Desk. */
export const periodQuery = (p: Period) => (['last_year', '30d', '90d', 'custom', 'next_month'].includes(p.id)
  ? `period=custom&from=${p.start}&to=${p.end}` : `period=${p.id}`);

const KEY = 'lionbi:period';
type Kept = { id: PeriodId; start?: string; end?: string };
function readKept(): Kept | null {
  try { return JSON.parse(sessionStorage.getItem(KEY) ?? 'null') as Kept | null; } catch { return null; }
}

function resolve(kept: Kept | null, allowed: readonly PeriodId[]): Period | null {
  if (!kept || !allowed.includes(kept.id)) return null;
  if (kept.id !== 'custom') { const [start, end] = rangeOf(kept.id); return { id: kept.id, start, end }; }
  return isDate(kept.start) && isDate(kept.end) ? { id: 'custom', start: kept.start, end: kept.end } : null;
}

/**
 * The period of this screen: the address first, then the last one picked on any
 * screen in this tab, then the screen's own default.
 */
export function usePeriod(fallback: Exclude<PeriodId, 'custom'>, allowed: readonly PeriodId[] = PAST): [Period, (next: Period) => void] {
  const [params, setParams] = useSearchParams();
  const [kept, setKept] = useState(readKept);
  const asked = params.get('period');
  const [start, end] = rangeOf(fallback);
  const period = (asked ? resolve({ id: asked as PeriodId, start: params.get('from') ?? undefined, end: params.get('to') ?? undefined }, allowed) : null)
    ?? resolve(kept, allowed) ?? { id: fallback, start, end };
  const choose = useCallback((next: Period) => {
    const keep: Kept = next.id === 'custom' ? next : { id: next.id };
    try { sessionStorage.setItem(KEY, JSON.stringify(keep)); } catch { /* Then it lasts only on this screen. */ }
    setKept(keep);
    setParams((old) => {
      const out = new URLSearchParams(old);
      out.set('period', next.id);
      if (next.id === 'custom') { out.set('from', next.start); out.set('to', next.end); } else { out.delete('from'); out.delete('to'); }
      return out;
    }, { replace: true });
  }, [setParams]);
  return [period, choose];
}

/** "December", "Last quarter" or "Nov 3 – Dec 9": what a heading calls the period. */
export function periodTitle(p: Period, lang: Lang): string {
  if (p.id === 'mtd' || p.id === 'last_month' || p.id === 'next_month') {
    const name = formatDate(lang, p.start, { month: 'long' });
    return lang === 'es' ? name : name[0].toUpperCase() + name.slice(1);
  }
  return p.id === 'custom' ? datesText(p, lang) : periodName(p.id);
}
export const datesText = (p: { start: string; end: string }, lang: Lang) => {
  const year = p.start.slice(0, 4) !== p.end.slice(0, 4) || p.end.slice(0, 4) !== String(new Date().getFullYear()) ? { year: 'numeric' as const } : {};
  const day = (v: string) => formatDate(lang, v, { month: 'short', day: 'numeric', ...year });
  return `${day(p.start)} – ${day(p.end)}`;
};
