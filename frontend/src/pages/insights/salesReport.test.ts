import { describe, expect, it } from 'vitest';
import {
  EMPTY_FILTERS, NO_BRAND, NO_REP, groupRows, highlights, presetRange, toCsv, type ReportData,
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
      changePct: -92.3, qty: 1, orders: 1, priorOrders: 1 }], 'Customer');
    const line = csv.split('\n')[1];
    expect(line.startsWith(`"'=HYPERLINK(""bad"")"`)).toBe(true);
    expect(line).toContain(',-12.00,-92.3,');
  });
});
