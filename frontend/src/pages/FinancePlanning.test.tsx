import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('../lib/api', () => ({ api: { get: mocks.get } }));

import { localIsoDate } from '../lib/localDate';
import { FinancePlanning, pathFor } from './FinancePlanning';

let root: Root | undefined;
let container: HTMLDivElement | undefined;
async function render(at = '/finance/planning') {
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => { root?.render(<MemoryRouter initialEntries={[at]}><FinancePlanning /></MemoryRouter>); });
  return container;
}

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  vi.clearAllMocks();
});
afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  root = undefined;
  container?.remove();
  container = undefined;
});

describe('FinancePlanning', () => {
  it('builds read-only planning paths', () => {
    expect(pathFor('ap', 'USD', 'brand')).toBe('/api/finance/planning/ap?currency=USD');
    expect(pathFor('cash', '', 'brand')).toBe('/api/finance/planning/cash-forecast?');
    expect(pathFor('ap', 'US', 'brand')).toBe('/api/finance/planning/ap?'); // still typing
    expect(pathFor('margins', 'USD', 'rep')).toContain('dimension=rep');
    expect(pathFor('brand', 'USD', 'brand')).toContain('/api/finance/planning/brand-pnl?start=');
  });

  it('shows AP amounts exactly as the server sent them', async () => {
    mocks.get.mockResolvedValue({
      report_status: 'available_unreconciled', source_system: 'quickbooks_online', as_of: '2026-12-21',
      currency: 'USD', open_total: '1860.49', overdue_total: '350.49', due_this_week_total: '1000.00',
      vendor_credits_available: '100.00',
      due_this_week: [{ due_date: '2026-12-24', vendor_name: 'Bodega Rioja', category: 'supplier', balance: '1000.00' }],
      overdue: [],
    });
    const el = await render();
    expect(mocks.get).toHaveBeenCalledWith('/api/finance/planning/ap?');
    expect(el.textContent).toContain('1860.49');
    expect(el.textContent).toContain('Bodega Rioja');
    expect(el.textContent).toContain('quickbooks_online');
  });

  it('asks for currency instead of showing amounts when unverified', async () => {
    mocks.get.mockResolvedValue({ report_status: 'unavailable', exceptions: ['currency_unverified'] });
    const el = await render();
    expect(el.textContent).toContain('Confirm your QuickBooks currency');
  });

  it('shows an outage message, never zeros', async () => {
    mocks.get.mockRejectedValue(new Error('503'));
    const el = await render();
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('No zero balances are implied');
  });

  it('opens the tab named in the address, and the first one for an unknown name', async () => {
    const cash = await render('/finance/planning?tab=cash');
    expect(cash.querySelector('[aria-selected="true"]')?.textContent).toBe('Cash forecast');
    await act(async () => root?.unmount());
    const other = await render('/finance/planning?tab=nonsense');
    expect(other.querySelector('[aria-selected="true"]')?.textContent).toBe('Bills to pay');
  });

  it('reports margins for this month when Home asks for it, with the total', async () => {
    mocks.get.mockResolvedValue({ report_status: 'available_unreconciled', currency: 'USD', rows: [],
      totals: { net_revenue: '468200.00', gross_margin: '146265.68', gross_margin_pct: '31.24', cost_coverage_pct: '94.0' } });
    const el = await render('/finance/planning?tab=margins&period=mtd');
    const today = localIsoDate(new Date());
    expect(mocks.get.mock.lastCall?.[0]).toContain(`start=${today.slice(0, 8)}01&end=${today}`);
    expect(el.textContent).toContain('31.24');
    expect(el.querySelector<HTMLSelectElement>('[aria-label="Period"]')?.value).toBe('mtd');
  });
});
