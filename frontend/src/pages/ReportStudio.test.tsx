import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), put: vi.fn(), delete: vi.fn() }));
vi.mock('../lib/api', () => ({ api }));
import { useLanguageStore } from '../lib/i18n';
import { ReportStudio } from './ReportStudio';

const en = { 'report.sales': 'Sales', 'report.stock': 'Stock on hand', 'report.profit': 'Profit estimate', 'about.sales': 'a', 'about.stock': 'b',
  customer: 'Customer', product: 'Product', item: 'Product', net_sales: 'Sales', prior_sales: 'Last year', change: 'Change', orders: 'Orders',
  on_hand: 'On hand', reorder_status: 'Reorder?', 'status.reorder': 'Time to reorder', 'note.sales_basis': 'After credits.' };
const sales = { report: 'sales', groups: ['customer', 'product'], columns: ['net_sales', 'prior_sales', 'change', 'orders'], dated: true, own_customers: null };
const stock = { report: 'stock', groups: ['item'], columns: ['on_hand', 'reorder_status'], dated: false, own_customers: null };
const result = { report: 'sales', columns: ['customer', 'net_sales', 'change'], rows: [['Bayside', '1200.50', '-30.00'], ['Metro', '90.00', '10.00']],
  total: ['', '1290.50', '-20.00'], currency: 'USD', start: '2026-12-01', end: '2026-12-31', notes: [{ code: 'sales_basis', count: 0 }],
  own_customers: false, read_at: '2026-12-31T10:00:00Z' };
let catalog: Record<string, unknown>;
let saved: unknown[];
let people: { id: string; name: string; role: string; can_have: string[]; reports: string[]; job_changed: boolean }[];
let root: Root, node: HTMLDivElement;
const flush = () => act(async () => { for (let i = 0; i < 12; i += 1) await Promise.resolve(); });
const open = async () => { await act(async () => { root.render(<ReportStudio />); }); await flush(); };
const button = (name: string) => [...node.querySelectorAll('button')].find((b) => (b.getAttribute('aria-label') ?? b.textContent)?.includes(name)) as HTMLButtonElement;
const click = async (name: string) => { await act(async () => { button(name).click(); }); await flush(); };

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  vi.clearAllMocks();
  useLanguageStore.setState({ lang: 'en' });
  catalog = { reports: [sales, stock], labels: { en, es: en }, can_manage: true };
  saved = [];
  people = [{ id: 'o', name: 'Boss', role: 'owner', can_have: ['sales', 'stock', 'profit'], reports: ['sales', 'stock', 'profit'], job_changed: false },
    { id: 'r', name: 'Rita', role: 'sales_rep', can_have: ['sales', 'stock'], reports: ['sales'], job_changed: false },
    { id: 'm', name: 'Max', role: 'manager', can_have: ['sales', 'stock', 'profit'], reports: [], job_changed: true }];
  api.get.mockImplementation(async (path: string) => path.endsWith('/catalog') ? catalog : path.endsWith('/saved') ? { reports: saved }
    : { reports: ['sales', 'stock', 'profit'], people });
  api.post.mockResolvedValue(result);
  node = document.body.appendChild(document.createElement('div'));
  root = createRoot(node);
});
afterEach(async () => { await act(async () => root.unmount()); node.remove(); });

describe('Report Studio', () => {
  it('tells someone without reports whom to ask, and offers no owner tab', async () => {
    catalog = { ...catalog, reports: [], can_manage: false };
    await open();
    expect(node.textContent).toContain('No reports for you yet');
    expect(button('Who sees what')).toBeUndefined();
    expect(api.post).not.toHaveBeenCalled();
  });

  it('makes a report only when asked, and shows bars, totals and the exact rows', async () => {
    await open();
    expect(api.post).not.toHaveBeenCalled();
    await click('Make report');
    const [path, sent] = api.post.mock.calls[0];
    expect(path).toBe('/api/report-studio/run');
    expect(sent).toMatchObject({ report: 'sales', group_by: 'customer', columns: ['net_sales', 'prior_sales', 'change', 'orders'] });
    expect(node.querySelector('tbody')!.textContent).toBe('Bayside$1,200.50-$30.00Metro$90.00$10.00');
    expect(node.querySelector('tfoot')!.textContent).toBe('Total$1,290.50-$20.00');
    expect(node.querySelectorAll('.studio__chart li')).toHaveLength(2);
    expect(node.textContent).toContain('Not reconciled');
  });

  it('clears old figures when a choice changes, and ignores a late answer', async () => {
    await open();
    await click('Make report');
    await click('Product');
    expect(node.querySelector('table')).toBeNull();
    let finish: (v: unknown) => void = () => undefined;
    api.post.mockReturnValueOnce(new Promise((r) => { finish = r; }));
    await click('Make report');
    await click('Stock on hand');
    await act(async () => { finish(result); });
    await flush();
    expect(node.querySelector('table')).toBeNull();
  });

  it('sends no dates for a report about now', async () => {
    await open();
    await click('Stock on hand');
    api.post.mockResolvedValue({ ...result, report: 'stock', columns: ['item', 'on_hand', 'reorder_status'], rows: [['Wine', '10.5', 'reorder']], total: null, start: null, end: null, currency: null, notes: [] });
    await click('Make report');
    expect(api.post.mock.calls[0][1]).toEqual({ report: 'stock', group_by: 'item', columns: ['on_hand', 'reorder_status'], start: null, end: null });
    expect(node.querySelector('tbody')!.textContent).toBe('Wine10.5Time to reorder');
  });

  it('shows the server\'s reason and no figures when a report fails', async () => {
    api.post.mockRejectedValue(new Error('You do not have access to this report'));
    await open();
    await click('Make report');
    expect(node.querySelector('[role=alert]')!.textContent).toContain('You do not have access');
    expect(node.querySelector('table')).toBeNull();
  });

  it('opens a saved report with fresh figures', async () => {
    saved = [{ id: 's1', name: 'My December', definition: { report: 'sales', group_by: 'product', columns: ['net_sales'], start: '2026-12-01', end: '2026-12-31' } }];
    await open();
    await click('My December');
    expect(api.post).toHaveBeenCalledWith('/api/report-studio/run', expect.objectContaining({ group_by: 'product', columns: ['net_sales'] }));
    expect(node.querySelector('.studio__result h2')!.textContent).toBe('My December');
  });

  it('lets the owner give and take a report with one tap', async () => {
    api.put.mockImplementation(async (path: string, body: { reports: string[] }) => ({ ...people.find((p) => path.endsWith(`/${p.id}`)), ...body, job_changed: false }));
    await open();
    await click('Who sees what');
    const row = (name: string) => [...node.querySelectorAll('.studio__people > li')].find((li) => li.textContent?.startsWith(name))!;
    expect(node.querySelectorAll('.studio__people > li')).toHaveLength(2);
    expect(node.textContent).toContain('Always sees everything: Boss');
    expect(row('Rita').textContent).not.toContain('Profit');
    expect(row('Max').textContent).toContain('new job');
    const chip = (name: string, report: string) => [...row(name).querySelectorAll('button')].find((b) => b.textContent === report)!;
    await act(async () => { chip('Max', 'Profit estimate').click(); }); await flush();
    expect(api.put).toHaveBeenLastCalledWith('/api/report-studio/access/m', { reports: ['profit'] });
    expect(chip('Max', 'Profit estimate').getAttribute('aria-pressed')).toBe('true');
    await act(async () => { chip('Rita', 'Sales').click(); }); await flush();
    expect(api.put).toHaveBeenLastCalledWith('/api/report-studio/access/r', { reports: [] });
  });

  it('shows what is really in force when a change is not saved', async () => {
    api.put.mockRejectedValue(new Error('Not confirmed'));
    await open();
    await click('Who sees what');
    await click('Give all to Rita');
    expect(node.querySelector('[role=alert]')!.textContent).toContain('Not confirmed');
    expect(api.get.mock.calls.filter(([p]) => p.endsWith('/access'))).toHaveLength(2);
  });
});
