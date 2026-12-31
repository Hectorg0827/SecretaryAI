import { describe, expect, it } from 'vitest';
import {
  BLANK, EMPTY_FILTERS, NO_BRAND, NO_REP, OTHER, OTHER_AMOUNTS, drillGroup, groupRows, highlights, presetRange, rowView, toCsv, trend,
  type Fact, type ReportData,
} from './salesReport';

// facts: [period, invoice, customer, product, rep, cents, qty]
const data: ReportData = {
  period: { start: '2026-01-01', end: '2026-03-31' },
  prior_period: { start: '2025-01-01', end: '2025-03-31' },
  customers: [{ id: 'C1', name: 'Acme Liquors' }, { id: 'C2', name: 'Bay Wines' }, { id: 'C3', name: 'Corner Store' }],
  products: [
    { id: 'A', name: 'Reposado', sku: 'REP', brand: 'Casa Verde', brand_source: 'quickbooks', auto_brand: 'Casa Verde' },
    { id: 'B', name: 'Blanco', sku: '', brand: '', brand_source: 'none', auto_brand: null },
  ],
  reps: ['', 'Ana'],
  facts: [
    [0, 0, 0, 0, 1, 10000, 2],   // C1 now: A $100 (Ana)
    [0, 0, 0, 1, 1, 5000, 1],    // C1 now: B $50 same invoice
    [0, 1, 1, 0, 0, 3000, 1],    // C2 now: A $30 (no rep)
    [1, 2, 0, 0, 1, 8000, 2],    // C1 last year: A $80
    [1, 3, 2, 1, 0, 2000, 1],    // C3 last year only: B $20
  ],
};

describe('presetRange', () => {
  const today = new Date(2026, 10, 29); // Nov 29 2026
  it.each([
    ['mtd', ['2026-11-01', '2026-11-29']],
    ['last_month', ['2026-10-01', '2026-10-31']],
    ['qtd', ['2026-10-01', '2026-11-29']],
    ['last_quarter', ['2026-07-01', '2026-09-30']],
    ['ytd', ['2026-01-01', '2026-11-29']],
    ['last_12m', ['2025-11-30', '2026-11-29']],
  ] as const)('%s', (preset, expected) => {
    expect(presetRange(preset, today)).toEqual(expected);
  });
  it('last quarter in Q1 rolls back into last year', () => {
    expect(presetRange('last_quarter', new Date(2026, 1, 10))).toEqual(['2025-10-01', '2025-12-31']);
  });
});

describe('groupRows', () => {
  it('groups by customer with year-over-year change and distinct orders', () => {
    const rows = groupRows(data, 'customer', EMPTY_FILTERS);
    const acme = rows.find((r) => r.key === 'C1')!;
    expect(acme).toMatchObject({ sales: 150, priorSales: 80, change: 70, orders: 1, priorOrders: 1, qty: 3 });
    expect(acme.changePct).toBeCloseTo(87.5);
    expect(rows.find((r) => r.key === 'C3')).toMatchObject({ sales: 0, priorSales: 20, change: -20 });
    expect(rows.find((r) => r.key === 'C2')!.changePct).toBeNull();
  });

  it('groups by brand and rep with readable blanks', () => {
    expect(groupRows(data, 'brand', EMPTY_FILTERS).map((r) => r.label)).toEqual(['Casa Verde', NO_BRAND]);
    expect(groupRows(data, 'rep', EMPTY_FILTERS).map((r) => [r.label, r.sales])).toEqual([['Ana', 150], [NO_REP, 30]]);
  });

  it('applies filters to both periods and search to labels', () => {
    const byRep = groupRows(data, 'customer', { ...EMPTY_FILTERS, rep: 'Ana' });
    expect(byRep.map((r) => r.key)).toEqual(['C1']);
    expect(byRep[0].priorSales).toBe(80);
    expect(groupRows(data, 'customer', { ...EMPTY_FILTERS, brand: '' })).toHaveLength(3);
    expect(groupRows(data, 'customer', { ...EMPTY_FILTERS, search: 'bay' }).map((r) => r.key)).toEqual(['C2']);
  });
});

describe('clicking into a number', () => {
  it('can filter to what has no brand or no rep', () => {
    expect(groupRows(data, 'customer', { ...EMPTY_FILTERS, brand: BLANK }).map((r) => r.key)).toEqual(['C1', 'C3']);
    expect(groupRows(data, 'customer', { ...EMPTY_FILTERS, rep: BLANK }).map((r) => r.key)).toEqual(['C2', 'C3']);
  });

  it('moves to the next unanswered question and stops when none is left', () => {
    expect(drillGroup('brand', EMPTY_FILTERS)).toBe('customer');
    expect(drillGroup('brand', { ...EMPTY_FILTERS, customer: 'C1' })).toBe('product');
    expect(drillGroup('customer', { ...EMPTY_FILTERS, product: 'A', rep: 'Ana' })).toBeNull();
  });

  it('puts each row in one list', () => {
    const view = Object.fromEntries(groupRows(data, 'customer', EMPTY_FILTERS).map((r) => [r.key, rowView(r)]));
    expect(view).toEqual({ C1: 'growing', C2: 'new', C3: 'stopped' });
  });
});

describe('trend', () => {
  const dated = (facts: Fact[], period = data.period, prior_period = data.prior_period) => ({ ...data, facts, period, prior_period });

  it('adds up by month, lines last year up, and matches the totals', () => {
    const t = trend(dated([
      [0, 0, 0, 0, 1, 10000, 2, 0], [0, 1, 1, 0, 0, 3000, 1, 89], [1, 2, 0, 0, 1, 8000, 2, 31],
    ]), EMPTY_FILTERS);
    expect(t.unit).toBe('month');
    expect(t.points).toEqual([
      { start: '2026-01-01', sales: 100, prior: 0 },
      { start: '2026-02-01', sales: 0, prior: 80 },
      { start: '2026-03-01', sales: 30, prior: 0 },
    ]);
  });

  it('uses weeks for a short period and respects filters', () => {
    const t = trend(dated([[0, 0, 0, 0, 1, 500, 1, 6], [0, 1, 1, 0, 0, 700, 1, 7]],
      { start: '2026-03-01', end: '2026-03-20' }, { start: '2025-03-01', end: '2025-03-20' }), { ...EMPTY_FILTERS, customer: 'C2' });
    expect(t.unit).toBe('week');
    expect(t.points.map((p) => p.sales)).toEqual([0, 7, 0]);
  });

  it('keeps every dollar when last year had a 29 February', () => {
    const t = trend(dated([[1, 0, 0, 0, 0, 900, 1, 70]],
      { start: '2025-01-01', end: '2025-03-11' }, { start: '2024-01-01', end: '2024-03-11' }), EMPTY_FILTERS);
    expect(t.points.reduce((sum, p) => sum + p.prior, 0)).toBe(9);
  });

  it('draws nothing when the dates are missing', () => {
    expect(trend(data, EMPTY_FILTERS).points).toEqual([]);
  });
});

describe('highlights', () => {
  it('summarises totals, new and lost customers, growers and decliners', () => {
    const h = highlights(data, EMPTY_FILTERS);
    expect(h).toMatchObject({ sales: 180, priorSales: 100, orders: 2, priorOrders: 2, customers: 2, priorCustomers: 2 });
    expect(h.avgOrder).toBe(90);
    expect(h.newCustomers).toEqual(['Bay Wines']);
    expect(h.lostCustomers).toEqual(['Corner Store']);
    expect(h.topGrowers[0].label).toBe('Acme Liquors');
    expect(h.topDecliners[0].label).toBe('Corner Store');
  });
});

describe('toCsv', () => {
  it('keeps negative numbers numeric and neutralises formula-like names', () => {
    const csv = toCsv([{ key: 'x', label: '=HYPERLINK("bad")', sales: 1, priorSales: 13, change: -12,
      changePct: -92.3, qty: 1, priorQty: 4, qtyChange: -3, buyers: 1, orders: 1, priorOrders: 1 }], 'Customer');
    const line = csv.split('\n')[1];
    expect(line.startsWith(`"'=HYPERLINK(""bad"")"`)).toBe(true);
    expect(line).toContain(',-12.00,-92.3,');
  });
});

describe('credits and refunds', () => {
  const withCredits: ReportData = {
    ...data,
    products: [...data.products, { id: OTHER, name: 'x', sku: '', brand: '', brand_source: 'other', auto_brand: null }],
    facts: [
      ...data.facts,
      [0, -1, 0, 0, 1, -4000, -1],   // C1 returned one A
      [0, 0, 0, 2, 1, -500, 0],      // and had 5.00 off the whole invoice
      [0, -1, 2, 1, 0, -700, 0],     // C3 only got a credit this year
    ],
  };

  it('lower sales and quantity but are not orders', () => {
    const rows = groupRows(withCredits, 'customer', EMPTY_FILTERS);
    expect(rows.find((r) => r.key === 'C1')).toMatchObject({ sales: 105, qty: 2, orders: 1 });
    const h = highlights(withCredits, EMPTY_FILTERS);
    expect(h).toMatchObject({ sales: 128, orders: 2, customers: 2, avgOrder: 64 });
  });

  it('a customer with only a credit has stopped buying', () => {
    const corner = groupRows(withCredits, 'customer', EMPTY_FILTERS).find((r) => r.key === 'C3')!;
    expect(rowView(corner)).toBe('stopped');
    expect(highlights(withCredits, EMPTY_FILTERS).lostCustomers).toEqual(['Corner Store']);
  });

  it('keeps whole-invoice discounts apart from products that lack a brand', () => {
    const rows = groupRows(withCredits, 'brand', EMPTY_FILTERS);
    expect(rows.find((r) => r.key === OTHER)).toMatchObject({ label: OTHER_AMOUNTS, sales: -5 });
    expect(rows.find((r) => r.label === NO_BRAND)!.sales).toBe(43);
    expect(groupRows(withCredits, 'customer', { ...EMPTY_FILTERS, brand: OTHER }).map((r) => r.sales)).toEqual([-5]);
    expect(rows.reduce((t, r) => t + r.sales, 0)).toBe(highlights(withCredits, EMPTY_FILTERS).sales);
  });
});

it('compares quantities and counts distinct buyers under the same filters', () => {
  const sample: ReportData = { ...data, facts: [...data.facts,
    [0, 4, 0, 0, 1, 2500, 0.5], [0, -1, 2, 0, 1, -500, -0.25], [1, -1, 0, 0, 1, -500, -0.25],
  ] };
  const rows = groupRows(sample, 'product', { ...EMPTY_FILTERS, rep: 'Ana' });
  const product = rows.find(r => r.key === 'A')!;
  expect(product).toMatchObject({ qty: 2.25, priorQty: 1.75, qtyChange: 0.5, buyers: 1 });
  expect(toCsv([product], 'Product')).toContain(',2.25,2,1.75,0.5,1');
  expect(groupRows(sample, 'product', EMPTY_FILTERS)[0].buyers).toBe(2);
});
