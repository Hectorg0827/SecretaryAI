import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('../../lib/api', () => ({ api: { get: mocks.get } }));
vi.mock('../../hooks/useAuth', () => ({ useAuth: () => ({ role: 'owner', hasPermission: () => true }) }));
import { addUp, inShow, moneyLink, moneyPath, moneyText, readMoney, toCents, writeMoney, type MoneyPlace } from '../../lib/money';
import { readPlace } from '../../lib/dig';
import { MoneyPanel } from './MoneyPanel';

const say = (source: object) => ({ report_status: 'available_unreconciled', currency: 'USD', as_of: '2027-01-02', exceptions: [], ...source });
const invoice = (id: string, customer: string, balance: string, days: number, bucket: string) => ({ id, number: `10${id}`, customer_id: customer, customer_name: customer === 'c1' ? 'Bayside' : 'Corner Deli', date: '2026-10-01',
  due_date: '2026-11-01', total: '900.00', balance, bucket, days_late: days });
const OWED = say({ invoices: [invoice('1', 'c1', '100.10', 62, 'days_61_90'), invoice('2', 'c1', '50.00', 3, 'days_1_30'), invoice('3', 'c2', '70.05', 9, 'days_1_30'), invoice('4', 'c2', '11.00', 0, 'current')] });
const BILLS = say({ vendors: [{ vendor_id: 'v', vendor_name: 'Rioja SL', credits_available: '25.00' }], bills: [{ source_bill_id: 'b1', doc_number: 'F-9', vendor_id: 'v', vendor_name: 'Rioja SL', date: '2026-12-01', due_date: '2026-12-30',
  total: '300.00', balance: '200.00', days_overdue: 3, bucket: 'days_1_30', due_this_week: false, lines: [{ name: 'Rioja 12x750', detail: '', quantity: '4', unit_price: null, amount: '300.00' }] }] });
const CASH = say({ opening_cash: '500.00', bank_accounts: [{ name: 'Checking', balance: '500.00' }], doubtful_receivables_excluded: [], unscheduled: [],
  weeks: [{ week: 1, week_start: '2027-01-02', week_end: '2027-01-08', opening: '500.00', collections: '25.02', bills: '200.00', purchase_orders: '0.00', closing: '325.02', below_threshold: false }],
  entries: [{ type: 'invoice', id: '1', number: '101', party_id: 'c1', name: 'Bayside', due_date: '2026-11-01', expected: null, balance: '100.10', weeks: [{ week: 1, amount: '25.02' }], basis: 'late' },
    { type: 'bill', id: 'b1', number: 'F-9', party_id: 'v', name: 'Rioja SL', due_date: '2026-12-30', expected: '2026-12-30', balance: '200.00', weeks: [{ week: 1, amount: '200.00' }] }] });
const MARGIN = { totals: { net_revenue: '100.00', gross_margin: '40.00', gross_margin_pct: '40.0', cost_coverage_pct: '100.0' }, rows: [{ key: 'Rioja', label: 'Rioja', net_revenue: '100.00', gross_margin: '40.00', gross_margin_pct: '40.0', cost_coverage_pct: '100.0' }] };

let root: Root | undefined, el: HTMLDivElement, where = '';
function Where() { const l = useLocation(); where = l.pathname + l.search; return null; }
const settle = async () => { for (let i = 0; i < 4; i += 1) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };
const show = async (place: MoneyPlace) => {
  el = document.createElement('div'); document.body.appendChild(el); root = createRoot(el);
  await act(async () => { root?.render(<MemoryRouter initialEntries={[`/?period=mtd&money=${encodeURIComponent(writeMoney(place))}`]}><Where /><MoneyPanel /></MemoryRouter>); });
  await settle();
};
const press = async (start: string) => {
  const found = Array.from(el.querySelectorAll('button')).find((b) => b.textContent?.startsWith(start));
  if (!found) throw new Error(`no button ${start}: ${el.textContent}`);
  await act(async () => { found.click(); }); await settle();
};
beforeEach(() => { (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true; mocks.get.mockReset(); });
afterEach(async () => { await act(async () => root?.unmount()); el?.remove(); });

describe('money addresses and amounts', () => {
  it('keeps a place in the address and refuses a broken one', () => {
    const place: MoneyPlace = { view: 'margin', start: '2026-12-01', end: '2026-12-31', steps: [{ kind: 'brand', key: 'A~B & Co=1' }], by: 'account' };
    expect(readMoney(writeMoney(place))).toEqual(place);
    window.history.replaceState(null, '', '/?period=last_quarter&see=x');
    const kept = new URLSearchParams(moneyLink(place).slice(1));
    window.history.replaceState(null, '', '/');
    expect([kept.get('period'), kept.get('see'), readMoney(kept.get('money'))]).toEqual(['last_quarter', null, place]);
    for (const bad of [null, '', 'toString', 'margin', 'owed~customer=%E0%A4%A']) expect(readMoney(bad)).toBeNull();
    expect(moneyPath(place)).toBe('/api/finance/planning/margins?start=2026-12-01&end=2026-12-31&dimension=account&within=brand%3AA%7EB+%26+Co%3D1');
  });
  it('adds exact text, never floats', () => {
    expect(addUp(['0.10', '0.20', '90071992547409.93', '-0.05'])).toBe(9007199254741018n);
    expect(toCents('-1234.5')).toBe(-123450n);
    expect([moneyText('-1234.50', 'USD', 'en'), moneyText('1234567.05', 'EUR', 'en')]).toEqual(['−$1,234.50', 'EUR 1,234,567.05']);
  });
  it('knows which records a filter means', () => {
    const row = { due_date: '2027-01-15', bucket: 'current', late: 0, due_this_week: false };
    expect([inShow('late', row), inShow('open', row), inShow('week', row), inShow('2027-01-01..2027-01-31', row), inShow('2027-02-01..2027-02-28', row), inShow('days_1_30', row)]).toEqual([false, true, false, true, false, false]);
  });
});

describe('MoneyPanel', () => {
  it('goes from past due to the customer, the invoice and its products', async () => {
    mocks.get.mockResolvedValue(OWED);
    await show({ view: 'owed', steps: [] });
    expect(mocks.get).toHaveBeenCalledWith('/api/finance/planning/ar/collections?detail=true');
    expect(el.textContent).toContain('$220.15');      // late only
    expect(el.textContent).toContain('oldest 62 days late');
    await press('All open');
    expect(el.textContent).toContain('$231.15');
    await press('Bayside');
    expect(el.textContent).toContain('$150.10');
    await press('Invoice 101');
    for (const text of ['$100.10', '$900.00', '62 days late']) expect(el.textContent).toContain(text);
    await press('See the products on this invoice');
    const params = new URLSearchParams(where.split('?')[1]);
    expect([params.get('period'), params.get('money')]).toEqual(['mtd', null]);
    expect(readPlace(params.get('see'))).toEqual({ start: '2026-10-01', end: '2026-10-01', steps: [{ kind: 'account', key: 'c1' }, { kind: 'document', key: '1' }] });
  });

  it('goes from bills to the supplier, the bill and what is on it', async () => {
    mocks.get.mockResolvedValue(BILLS);
    await show({ view: 'bills', steps: [{ kind: 'show', key: 'late' }] });
    await press('Rioja SL');
    expect(el.textContent).toContain('a credit of $25.00 that is not applied');
    await press('Bill F-9');
    for (const text of ['$200.00', 'Rioja 12x750', '3 days late']) expect(el.textContent).toContain(text);
  });

  it('asks for the currency instead of failing on a deep link, and keeps an answer after the sign-in renews', async () => {
    mocks.get.mockResolvedValueOnce({ report_status: 'unavailable', exceptions: ['currency_unverified'] });
    await show({ view: 'owed', steps: [{ kind: 'customer', key: 'c1' }] });
    expect(el.textContent).toContain('set the company currency');
    await act(async () => root?.unmount()); el.remove();
    const token = (sub: string, n: number) => `h.${btoa(JSON.stringify({ sub, company_id: 'c', role: 'owner', exp: n }))}.s`;
    localStorage.setItem('secretary_token', token('me', 1));
    mocks.get.mockImplementationOnce(async () => { localStorage.setItem('secretary_token', token('me', 2)); return OWED; });
    await show({ view: 'owed', steps: [] });
    expect(el.textContent).toContain('$220.15');
    await act(async () => root?.unmount()); el.remove();
    mocks.get.mockImplementationOnce(async () => { localStorage.setItem('secretary_token', token('other', 2)); return BILLS; });
    await show({ view: 'bills', steps: [] });
    expect(el.textContent).not.toContain('Rioja');
    localStorage.clear();
  });

  it('opens the supplier credits', async () => {
    mocks.get.mockResolvedValue(BILLS);
    await show({ view: 'bills', steps: [{ kind: 'show', key: 'credits' }] });
    expect(el.textContent).toContain('$25.00');
    await press('Rioja SL');
    expect(el.textContent).toContain('Bill F-9');
  });

  it('shows what is in a cash week, and opens the bill behind it', async () => {
    mocks.get.mockImplementation(async (path: string) => (path.includes('cash') ? CASH : BILLS));
    await show({ view: 'cash', steps: [] });
    await press('Week of');
    for (const text of ['$325.02', 'starts with $500.00', 'Bayside · Invoice 101', 'part of $100.10', 'spread over several weeks']) expect(el.textContent).toContain(text);
    await press('Money in');
    expect(el.textContent).not.toContain('Rioja SL');
    expect(el.textContent).toContain('Bayside · Invoice 101');
    expect(el.textContent).toContain('$25.02');
    await press('Everything');
    await press('Rioja SL · Bill F-9');
    expect(el.textContent).toContain('Rioja 12x750');
  });

  it('goes from margin to the brand and its products', async () => {
    mocks.get.mockImplementation(async (path: string) => say(path.includes('within') ? { ...MARGIN, rows: [{ ...MARGIN.rows[0], key: '7', label: 'LF-750' }], within: [{ dimension: 'brand', key: 'Rioja', label: 'Rioja' }] } : MARGIN));
    await show({ view: 'margin', start: '2026-12-01', end: '2026-12-31', steps: [] });
    expect(el.textContent).toContain('40.0%');
    await press('Rioja');
    expect(mocks.get.mock.lastCall?.[0]).toContain('dimension=sku&within=brand%3ARioja');
    expect(el.textContent).toContain('LF-750');
  });

  it('never shows a failed read or a missing role as zero, and says when something is paid', async () => {
    mocks.get.mockRejectedValueOnce(Object.assign(new Error('no'), { status: 403 }));
    await show({ view: 'cash', steps: [] });
    expect(el.textContent).toContain('not part of your role');
    expect(el.textContent).not.toContain('$0');
    await act(async () => root?.unmount()); el.remove();
    mocks.get.mockRejectedValueOnce(new Error('503')).mockResolvedValue({ ...OWED, exceptions: ['invoice_rows_skipped'] });
    await show({ view: 'owed', steps: [{ kind: 'invoice', key: 'gone' }] });
    expect(el.textContent).toContain('does not mean it is zero');
    await press('Try again');
    expect(el.textContent).toContain('may have been paid');
    expect(el.textContent).toContain('could not be included');
  });
});
