import { useCallback } from 'react';
import { useSearchParams } from 'react-router-dom';
import { api } from './api';
import { readViewCache, writeViewCache } from './viewCache';

/**
 * The details panel that opens over any screen. Where it is lives in the
 * address (?see=…), so Back closes one level and a link opens the same place.
 */
export type Kind = 'rep' | 'account' | 'brand' | 'item' | 'state' | 'territory' | 'document';
export type GroupBy = Exclude<Kind, 'document'>;
export interface Step { kind: Kind; key: string }
export interface Place { start: string; end: string; steps: Step[]; by?: Kind }

const KINDS: readonly Kind[] = ['rep', 'account', 'brand', 'item', 'state', 'territory', 'document'];
const isKind = (v: string): v is Kind => (KINDS as readonly string[]).includes(v);

export const writePlace = ({ start, end, steps, by }: Place): string =>
  [`${start}~${end}`, ...steps.map((s) => `${s.kind}=${encodeURIComponent(s.key).replace(/~/g, '%7E')}`), ...(by ? [`by=${by}`] : [])].join('~');

export function readPlace(text: string | null): Place | null {
  if (!text) return null;
  const [start, end, ...rest] = text.split('~');
  if (![start, end].every((d) => /^\d{4}-\d{2}-\d{2}$/.test(d ?? ''))) return null;
  const place: Place = { start, end, steps: [] };
  for (const part of rest) {
    const cut = part.indexOf('=');
    const kind = part.slice(0, cut), value = part.slice(cut + 1);
    if (kind === 'by' && isKind(value)) place.by = value;
    else if (isKind(kind)) { try { place.steps.push({ kind, key: decodeURIComponent(value) }); } catch { return null; } }
  }
  return place;
}

/** For a link: the same page, with its period and filters, and the panel open. */
export function digLink(place: Place): string {
  const out = new URLSearchParams(window.location.search);
  out.delete('money'); // one panel at a time
  out.set('see', writePlace(place));
  return `?${out}`;
}

export function useDig(): { place: Place | null; open: (place: Place) => void; close: () => void } {
  const [params, setParams] = useSearchParams();
  const go = useCallback((place: Place | null) => setParams((old) => {
    const out = new URLSearchParams(old);
    if (place) { out.delete('money'); out.set('see', writePlace(place)); } else out.delete('see');
    return out;
  }), [setParams]);
  return { place: readPlace(params.get('see')), open: go, close: useCallback(() => go(null), [go]) };
}

// ── the sales behind it ──────────────────────────────────────────────────────

export interface Doc {
  key: string; date: string; account: number; rep: number; kind: 'invoice' | 'receipt' | 'credit';
  number?: string | null; due?: string | null; total?: string | null; tax?: string | null; balance?: string | null;
}
export interface Detail {
  period: { start: string; end: string };
  reps: { key: string; name: string }[];
  accounts: { key: string; name: string; state: string; territory: string }[];
  items: { key: string; name: string; brand: string; sku: string }[];
  documents: Doc[];
  /** [document, item, whole cents, quantity as exact text] */
  lines: [number, number, number, string | null][];
  scope: 'own_accounts' | 'all_accounts'; invoices_invalid: number | null;
}

/** Who is signed in. The same person after the sign-in renewed itself. */
export function signedIn(): string | null {
  let token: string | null = null;
  try {
    token = localStorage.getItem('secretary_token');
    const part = JSON.parse(atob(token!.split('.')[1].replace(/-/g, '+').replace(/_/g, '/'))) as { sub?: string; company_id?: string; role?: string };
    return part.sub ? `${part.sub}|${part.company_id}|${part.role}` : token;
  } catch { return token; }
}

export async function readDetail(start: string, end: string, fresh = false): Promise<Detail> {
  const key = `dig:${start}:${end}`;
  const kept = fresh ? null : readViewCache<Detail>(key);
  if (kept) return kept;
  const who = signedIn();
  const data = await api.get<Detail>(`/api/sales-ops/reports/detail?start=${start}&end=${end}`);
  if (!Array.isArray(data?.lines) || !Array.isArray(data.documents)) throw new Error('The sales came back incomplete');
  // Someone else signed in while this was being read: it is not theirs to keep.
  if (signedIn() !== who) throw new Error('The sign-in changed');
  writeViewCache(key, data);
  return data;
}

/** ``name=`` finds a rep by name, for screens that know only the name on the invoice. */
const same = (step: Step, key: string, name: string) => step.key === key || step.key === `name=${name}`;

export function matches(d: Detail, [doc, item]: Detail['lines'][number], steps: Step[]): boolean {
  const paper = d.documents[doc], account = d.accounts[paper.account], rep = d.reps[paper.rep], product = d.items[item];
  return steps.every((s) => {
    switch (s.kind) {
      case 'rep': return same(s, rep.key, rep.name);
      case 'account': return s.key === account.key;
      case 'state': return s.key === account.state;
      case 'territory': return s.key === account.territory;
      case 'brand': return s.key === product.brand;
      case 'item': return s.key === product.key;
      case 'document': return s.key === paper.key;
    }
  });
}

export interface Row { key: string; name: string; detail?: string; cents: number; documents: number; doc?: Doc }

/** Rows of one kind under these steps, biggest first; documents newest first. */
export function rowsOf(d: Detail, steps: Step[], by: Kind): Row[] {
  const rows = new Map<string, Row & { seen: Set<number> }>();
  for (const line of d.lines) {
    if (!matches(d, line, steps)) continue;
    const doc = d.documents[line[0]], account = d.accounts[doc.account], item = d.items[line[1]], rep = d.reps[doc.rep];
    const [key, name, detail]: [string, string, string?] = by === 'rep' ? [rep.key, rep.name] : by === 'account' ? [account.key, account.name, account.state]
      : by === 'brand' ? [item.brand, item.brand] : by === 'item' ? [item.key, item.name, item.sku]
        : by === 'state' ? [account.state, account.state] : by === 'territory' ? [account.territory, account.territory] : [doc.key, doc.number ?? ''];
    const row = rows.get(key) ?? { key, name, detail, cents: 0, documents: 0, seen: new Set<number>(), ...(by === 'document' ? { doc } : {}) };
    row.cents += line[2];
    if (doc.kind !== 'credit') row.seen.add(line[0]);
    rows.set(key, row);
  }
  return [...rows.values()].map(({ seen, ...row }) => ({ ...row, documents: seen.size }))
    .sort((a, b) => (by === 'document' ? b.doc!.date.localeCompare(a.doc!.date) || b.key.localeCompare(a.key) : b.cents - a.cents || a.name.localeCompare(b.name)));
}

const NEXT: Record<Kind, Kind[]> = {
  rep: ['account', 'document'], account: ['document'], brand: ['item', 'account', 'document'], item: ['account', 'document'],
  state: ['account', 'document'], territory: ['account', 'document'], document: ['document'],
};
/** What to show under the last step: a rep's customers, a customer's invoices… */
export function nextKind(steps: Step[], ownOnly = false): Kind {
  const last = steps[steps.length - 1];
  if (!last) return ownOnly ? 'account' : 'rep';
  return NEXT[last.kind].find((k) => !steps.some((s) => s.kind === k)) ?? 'document';
}

/** Whole cents to text without float rounding. */
export function centsText(cents: number, lang: string): string {
  const whole = Math.trunc(Math.abs(cents) / 100).toLocaleString(lang === 'es' ? 'es-419' : 'en-US');
  return `${cents < 0 ? '−' : ''}$${whole}${lang === 'es' ? ((1.1).toLocaleString('es-419')[1]) : '.'}${String(Math.abs(cents) % 100).padStart(2, '0')}`;
}
