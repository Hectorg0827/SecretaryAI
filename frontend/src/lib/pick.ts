import { api } from './api';

/** Something you can choose by name. ``id`` is what the form sends. */
export interface Choice { id: string; name: string; detail?: string; words?: string }
export interface CustomerChoice extends Choice { state: string; email: string }
/** ``order-products`` is by QuickBooks id, so it also holds products without an item number. */
export type ListName = 'customers' | 'products' | 'suppliers' | 'order-products';

type Row = { id: string; name: string; city?: string; state?: string; email?: string; rep?: string; sku?: string };

const missing = new Map<ListName, number>();
/** Products QuickBooks holds without a code: they cannot be chosen, so say so. */
export const withoutCode = () => missing.get('products') ?? 0;

const partial = new Set<ListName>();
/** QuickBooks did not answer, so only the products saved in Lion BI are shown. */
export const productsIncomplete = () => partial.has('products');

const KEEP_MS = 180_000;
const lists = new Map<string, { at: number; list: Promise<CustomerChoice[]> }>();

/** One read per list for three minutes, and never shared between sign-ins. A failed read is not kept. */
export function readList(name: ListName): Promise<CustomerChoice[]> {
  let who = '';
  try { who = localStorage.getItem('secretary_token') ?? ''; } catch { /* storage is blocked: read again each time */ }
  const key = `${who}:${name}`;
  const kept = lists.get(key);
  if (who && kept && Date.now() - kept.at < KEEP_MS) return kept.list;
  const list = api.get<{ items: Row[]; without_code?: number; complete?: boolean }>(name === 'order-products' ? '/api/sales-ops/order-entry/products' : `/api/pick/${name}`).then(({ items, without_code, complete }) => {
    if (!Array.isArray(items)) throw new Error('The list came back incomplete');
    missing.set(name, without_code ?? 0);
    if (complete === false) partial.add(name); else partial.delete(name);
    return items.map((r) => ({
      id: r.id, name: r.name, state: r.state ?? '', email: r.email ?? '',
      detail: name === 'customers' ? [[r.city, r.state].filter(Boolean).join(', '), r.rep].filter(Boolean).join(' · ')
        : name === 'products' ? r.id : r.sku ?? '',
    }));
  });
  for (const old of lists.keys()) if (!old.startsWith(`${who}:`)) lists.delete(old);
  lists.set(key, { at: Date.now(), list });
  list.catch(() => { if (lists.get(key)?.list === list) lists.delete(key); });
  return list;
}

const plain = (text: string) => text.normalize('NFD').replace(/\p{M}/gu, '').toLowerCase();

/** Every word typed must be found, in any order, accents or not. Names that start with it come first. */
export function search<T extends Choice>(choices: T[], typed: string): T[] {
  const asked = plain(typed).trim();
  if (!asked) return choices;
  const words = asked.split(/\s+/);
  const rank = (c: T) => {
    const name = plain(c.name);
    return name.startsWith(asked) || plain(c.id) === asked ? 0 : name.split(/[^\p{L}\p{N}]+/u).some((w) => w.startsWith(words[0])) ? 1 : 2;
  };
  return choices
    .filter((c) => { const all = plain(`${c.name} ${c.detail ?? ''} ${c.words ?? ''}`); return words.every((w) => all.includes(w)); })
    .map((c) => [rank(c), c] as const).sort((a, b) => a[0] - b[0]).map(([, c]) => c);
}
