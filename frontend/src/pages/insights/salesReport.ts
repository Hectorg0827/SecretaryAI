/**
 * Pure helpers for the year-over-year sales report. The backend sends one
 * compact fact per product line for the chosen period (p=0) and the same
 * period last year (p=1); everything here runs in the browser so changing a
 * grouping or filter is instant and never re-reads QuickBooks.
 */

export type GroupBy = 'customer' | 'brand' | 'rep' | 'product';
export type Preset = 'mtd' | 'last_month' | 'qtd' | 'last_quarter' | 'ytd' | 'last_12m' | 'custom';

/**
 * [period, invoice, customer, product, rep, sales_cents, qty, day inside its own period]
 * invoice is -1 on a credit or refund: it lowers sales but is not an order.
 */
export type Fact = [number, number, number, number, number, number, number, number?];

export interface ReportProduct {
  id: string; name: string; sku: string; brand: string;
  brand_source: 'override' | 'quickbooks' | 'none' | 'other'; auto_brand: string | null;
}

export interface ReportData {
  period: { start: string; end: string };
  prior_period: { start: string; end: string };
  facts: Fact[];
  customers: { id: string; name: string }[];
  products: ReportProduct[];
  reps: string[];
}

export interface Filters {
  customer: string; brand: string; rep: string; product: string; search: string;
}

export const EMPTY_FILTERS: Filters = { customer: '', brand: '', rep: '', product: '', search: '' };
/** Filter value for "has no brand" / "no rep"; an empty filter means everything. */
export const BLANK = '(blank)';
/** The "product" that holds what no product explains: invoice discounts, freight, rounding. */
export const OTHER = '(other)';
export const OTHER_AMOUNTS = 'Discounts, freight and other';
export const NO_CUSTOMER = 'No customer on the sale';
export const NO_BRAND = 'No brand';
export const NO_REP = 'No rep on invoice';

export interface Row {
  key: string; label: string;
  sales: number; priorSales: number; change: number; changePct: number | null;
  qty: number; priorQty: number; qtyChange: number; buyers: number; orders: number; priorOrders: number;
}

const iso = (d: Date) => {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
};

/** [start, end] ISO dates for a preset, using the viewer's local "today". */
export function presetRange(preset: Exclude<Preset, 'custom'>, today = new Date()): [string, string] {
  const y = today.getFullYear();
  const m = today.getMonth();
  const q = Math.floor(m / 3) * 3;
  switch (preset) {
    case 'mtd': return [iso(new Date(y, m, 1)), iso(today)];
    case 'last_month': return [iso(new Date(y, m - 1, 1)), iso(new Date(y, m, 0))];
    case 'qtd': return [iso(new Date(y, q, 1)), iso(today)];
    case 'last_quarter': return [iso(new Date(y, q - 3, 1)), iso(new Date(y, q, 0))];
    case 'ytd': return [iso(new Date(y, 0, 1)), iso(today)];
    case 'last_12m': {
      const start = new Date(y, m, today.getDate());
      start.setDate(start.getDate() - 364);
      return [iso(start), iso(today)];
    }
  }
}

export const PRESET_LABELS: Record<Preset, string> = {
  mtd: 'Month to date', last_month: 'Last month', qtd: 'Quarter to date',
  last_quarter: 'Last quarter', ytd: 'Year to date', last_12m: 'Last 12 months', custom: 'Custom',
};

const brandKey = (p?: ReportProduct) => (p?.id === OTHER ? OTHER : p?.brand || '');
const isOrder = (fact: Fact) => fact[1] >= 0;

function keyFor(data: ReportData, fact: Fact, group: GroupBy): [string, string] {
  switch (group) {
    case 'customer': {
      const c = data.customers[fact[2]];
      return [c?.id ?? String(fact[2]), c?.name ?? '?'];
    }
    case 'product': {
      const p = data.products[fact[3]];
      if (p?.id === OTHER) return [OTHER, OTHER_AMOUNTS];
      return [p?.id ?? String(fact[3]), p ? (p.sku ? `${p.name} (${p.sku})` : p.name) : '?'];
    }
    case 'brand': {
      const brand = brandKey(data.products[fact[3]]);
      return [brand, brand === OTHER ? OTHER_AMOUNTS : brand || NO_BRAND];
    }
    case 'rep': {
      const rep = data.reps[fact[4]] || '';
      return [rep, rep || NO_REP];
    }
  }
}

export function matches(data: ReportData, fact: Fact, f: Filters): boolean {
  if (f.customer && data.customers[fact[2]]?.id !== f.customer) return false;
  if (f.product && data.products[fact[3]]?.id !== f.product) return false;
  if (f.brand && (brandKey(data.products[fact[3]]) || BLANK) !== f.brand) return false;
  if (f.rep && (data.reps[fact[4]] || BLANK) !== f.rep) return false;
  return true;
}

const pct = (now: number, before: number): number | null =>
  before === 0 ? null : ((now - before) / Math.abs(before)) * 100;

/** Group filtered facts; rows sorted by this period's sales, largest first. */
export function groupRows(data: ReportData, group: GroupBy, f: Filters): Row[] {
  const acc = new Map<string, { label: string; cur: number; pri: number; qty: number; prev: number; buyers: Set<number>; o: Set<number>; po: Set<number> }>();
  for (const fact of data.facts) {
    if (!matches(data, fact, f)) continue;
    const [key, label] = keyFor(data, fact, group);
    let row = acc.get(key);
    if (!row) { row = { label, cur: 0, pri: 0, qty: 0, prev: 0, buyers: new Set(), o: new Set(), po: new Set() }; acc.set(key, row); }
    if (fact[0] === 0) {
      row.cur += fact[5];
      row.qty += fact[6];
      if (isOrder(fact)) {
        row.o.add(fact[1]);
        const id = data.customers[fact[2]]?.id;
        if (id && id !== BLANK) row.buyers.add(fact[2]);
      }
    } else {
      row.pri += fact[5];
      row.prev += fact[6];
      if (isOrder(fact)) row.po.add(fact[1]);
    }
  }
  const search = f.search.trim().toLowerCase();
  const rows: Row[] = [];
  for (const [key, r] of acc) {
    if (search && !r.label.toLowerCase().includes(search)) continue;
    rows.push({
      key, label: r.label, sales: r.cur / 100, priorSales: r.pri / 100,
      change: (r.cur - r.pri) / 100, changePct: pct(r.cur, r.pri),
      qty: Math.round(r.qty * 100) / 100, priorQty: Math.round(r.prev * 100) / 100,
      qtyChange: (Math.round(r.qty * 100) - Math.round(r.prev * 100)) / 100,
      buyers: r.buyers.size, orders: r.o.size, priorOrders: r.po.size,
    });
  }
  return rows.sort((a, b) => b.sales - a.sales || a.label.localeCompare(b.label));
}

/** Which rows to show, comparing this period with the same dates last year. */
export type View = 'all' | 'growing' | 'down' | 'new' | 'stopped';

/** Every row belongs to at most one of growing, down, new and stopped. */
export function rowView(r: Row): Exclude<View, 'all'> | null {
  if (r.orders > 0 && r.priorOrders === 0) return 'new';
  if (r.orders === 0 && r.priorOrders > 0) return 'stopped';
  if (r.change > 0) return 'growing';
  return r.change < 0 ? 'down' : null;
}

/** Where a click on a row leads: the next question about it, skipping ones already answered. */
const NEXT: Record<GroupBy, GroupBy[]> = {
  customer: ['product', 'brand', 'rep'],
  brand: ['customer', 'product', 'rep'],
  rep: ['customer', 'brand', 'product'],
  product: ['customer', 'rep', 'brand'],
};

export function drillGroup(group: GroupBy, f: Filters): GroupBy | null {
  return NEXT[group].find((next) => !f[next] && !(next === 'brand' && (f.product || group === 'product'))) ?? null;
}

export interface TrendPoint { start: string; sales: number; prior: number }

/** Up to 10 weeks is drawn by week, anything longer by calendar month. */
export function trend(data: ReportData, f: Filters): { unit: 'week' | 'month'; points: TrendPoint[] } {
  const at = (from: string, day: number) => {
    const [y, m, d] = from.split('-').map(Number);
    return new Date(y, m - 1, d + day);
  };
  const first = at(data.period.start, 0);
  const priorFirst = at(data.prior_period.start, 0);
  const days = Math.round((at(data.period.end, 0).getTime() - first.getTime()) / 86_400_000) + 1;
  const unit = days <= 70 ? 'week' : 'month';
  const month = (d: Date, from: Date) => (d.getFullYear() - from.getFullYear()) * 12 + d.getMonth() - from.getMonth();
  const slot = (day: number, from: Date, iso0: string) => (unit === 'week' ? Math.floor(day / 7) : month(at(iso0, day), from));
  const size = slot(days - 1, first, data.period.start) + 1;
  const cur = new Array<number>(size).fill(0);
  const pri = new Array<number>(size).fill(0);
  for (const fact of data.facts) {
    // Older saved answers have no day: draw nothing instead of a wrong shape.
    if (fact[7] === undefined) return { unit, points: [] };
    if (!matches(data, fact, f)) continue;
    // 29 February can push last year one step past the end; keep it in the last slot.
    if (fact[0] === 0) cur[Math.min(size - 1, slot(fact[7], first, data.period.start))] += fact[5];
    else pri[Math.min(size - 1, slot(fact[7], priorFirst, data.prior_period.start))] += fact[5];
  }
  return { unit, points: cur.map((cents, i) => ({
    start: iso(unit === 'week' ? at(data.period.start, i * 7)
      : i === 0 ? first : new Date(first.getFullYear(), first.getMonth() + i, 1)),
    sales: cents / 100, prior: pri[i] / 100,
  })) };
}

export interface Highlights {
  sales: number; priorSales: number; changePct: number | null;
  orders: number; priorOrders: number;
  customers: number; priorCustomers: number;
  avgOrder: number | null; priorAvgOrder: number | null;
  newCustomers: string[]; lostCustomers: string[];
  topGrowers: Row[]; topDecliners: Row[];
  brandGrowers: Row[]; brandDecliners: Row[];
}

export function highlights(data: ReportData, f: Filters): Highlights {
  let cur = 0; let pri = 0;
  const o = new Set<number>(); const po = new Set<number>();
  const c = new Set<number>(); const pc = new Set<number>();
  for (const fact of data.facts) {
    if (!matches(data, fact, f)) continue;
    if (fact[0] === 0) { cur += fact[5]; if (isOrder(fact)) { o.add(fact[1]); c.add(fact[2]); } }
    else { pri += fact[5]; if (isOrder(fact)) { po.add(fact[1]); pc.add(fact[2]); } }
  }
  const noSearch = { ...f, search: '' };
  const byCustomer = groupRows(data, 'customer', noSearch);
  const byBrand = groupRows(data, 'brand', noSearch).filter((r) => r.key !== OTHER);
  const up = (rows: Row[]) => rows.filter((r) => r.change > 0).sort((a, b) => b.change - a.change).slice(0, 3);
  const down = (rows: Row[]) => rows.filter((r) => r.change < 0).sort((a, b) => a.change - b.change).slice(0, 3);
  return {
    sales: cur / 100, priorSales: pri / 100, changePct: pct(cur, pri),
    orders: o.size, priorOrders: po.size,
    customers: c.size, priorCustomers: pc.size,
    avgOrder: o.size ? cur / 100 / o.size : null,
    priorAvgOrder: po.size ? pri / 100 / po.size : null,
    newCustomers: byCustomer.filter((r) => rowView(r) === 'new').map((r) => r.label),
    lostCustomers: byCustomer.filter((r) => rowView(r) === 'stopped').map((r) => r.label),
    topGrowers: up(byCustomer), topDecliners: down(byCustomer),
    brandGrowers: up(byBrand), brandDecliners: down(byBrand),
  };
}

export function toCsv(rows: Row[], groupLabel: string): string {
  const quote = (s: string) => (/[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s);
  // Names come from QuickBooks: neutralise spreadsheet formula injection.
  const text = (s: string) => quote(/^[=+\-@\t\r]/.test(s) ? `'${s}` : s);
  const head = [groupLabel, 'This period', 'Same period last year', 'Change', 'Change %', 'Qty', 'Orders', 'Qty last year', 'Qty change', 'Buying customers'];
  const body = rows.map((r) => [
    text(r.label), r.sales.toFixed(2), r.priorSales.toFixed(2), r.change.toFixed(2),
    r.changePct === null ? '' : r.changePct.toFixed(1), String(r.qty), String(r.orders), String(r.priorQty), String(r.qtyChange), String(r.buyers),
  ].join(','));
  return [head.map(text).join(','), ...body].join('\n');
}
