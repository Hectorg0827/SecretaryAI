import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({ get: vi.fn(), role: 'owner' }));
vi.mock('../lib/api', () => ({ api: { get: mocks.get } }));
vi.mock('../hooks/useAuth', () => ({ useAuth: () => ({ role: mocks.role }) }));

import { FinanceWorkspace, groupDigits } from './FinanceWorkspace';

let root: Root | undefined;
let container: HTMLDivElement | undefined;
async function render() {
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => { root?.render(<MemoryRouter><FinanceWorkspace /></MemoryRouter>); });
  return container;
}

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  vi.clearAllMocks();
  mocks.role = 'owner';
});
afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  root = undefined;
  container?.remove();
  container = undefined;
});

describe('finance workspace server-scoped rendering', () => {
  it('renders only returned AR scope without AP, ledger or customer identity', async () => {
    mocks.get.mockResolvedValue({
      role: 'ar_specialist', authorized_scopes: ['ar'],
      snapshot_generated_at: '2026-11-10T05:00:00Z', source_quality: 'partial',
      currency_verified: false, ledger_reconciled: false,
      sections: { ar: { status: 'observed', headers_examined: 7, open_count: 2,
        overdue_count: 1, due_date_missing_count: 0, variance_detected: null,
        note: 'Sandbox counts only' } },
    });
    const node = await render();
    expect(mocks.get).toHaveBeenCalledWith('/api/finance/workspace');
    expect(node.textContent).toContain('Accounts Receivable');
    expect(node.textContent).toContain('Open invoices: 2');
    expect(mocks.get).not.toHaveBeenCalledWith('/api/finance/planning/ap');
    expect(node.textContent).not.toContain('Accounts Payable');
    expect(node.textContent).not.toContain('Pricing & Billbacks');
    expect(node.textContent).not.toContain('Customer');
  });

  it('shows unavailable, never a zero balance, on a denied or failed read', async () => {
    mocks.get.mockRejectedValue(new Error('403'));
    const node = await render();
    expect(node.querySelector('[role="alert"]')?.textContent).toContain('unavailable');
    expect(node.textContent).not.toContain('Open: 0');
    expect(node.textContent).not.toContain('Accounts Receivable');
  });

  const AR = { report_status: 'available_unreconciled', currency: 'USD', as_of: '2026-12-28',
    totals: { total_open: '1234567.80', total_overdue: '300.00', total_collectible_overdue: '250.00' } };
  const AP = { report_status: 'available_unreconciled', currency: 'USD', as_of: '2026-12-28',
    open_total: '1860.49', overdue_total: '350.49', due_this_week_total: '1000.00' };
  const status = (code: number) => Object.assign(new Error(String(code)), { status: code });
  const routes = (map: Record<string, unknown>) => mocks.get.mockImplementation((path: string) => {
    const value = map[path];
    return value instanceof Error ? Promise.reject(value) : Promise.resolve(value);
  });

  it('shows real amounts from QuickBooks before the first nightly summary exists', async () => {
    routes({ '/api/finance/workspace': status(503), '/api/finance/planning/ar/collections': AR, '/api/finance/planning/ap': AP });
    const text = (await render()).textContent;
    expect(text).toContain('USD 1,234,567.80');
    expect(text).toContain('USD 1,860.49');
    expect(text).not.toContain('not assessed');
  });

  it('gives ledger and pricing something useful instead of an empty "not assessed" box', async () => {
    const none = { status: 'not_assessed', note: 'x' };
    routes({ '/api/finance/workspace': { authorized_scopes: ['ap', 'ar', 'ledger', 'pricing'],
      snapshot_generated_at: '2026-12-28T05:00:00Z', sections: { ar: none, ap: none, ledger: none, pricing: none } },
    '/api/finance/planning/ar/collections': AR, '/api/finance/planning/ap': AP });
    const node = await render();
    expect(node.textContent).not.toContain('not assessed');
    expect(Array.from(node.querySelectorAll('a')).map((a) => a.getAttribute('href'))).toEqual([
      '/finance/planning?tab=ap', '/finance/planning?tab=collections', '/finance/planning?tab=cash', '/finance/planning?tab=margins']);
  });

  it('hides a department the server refuses, and marks a failed one without a zero', async () => {
    routes({ '/api/finance/workspace': status(503), '/api/finance/planning/ar/collections': AR, '/api/finance/planning/ap': status(403) });
    let node = await render();
    expect(node.textContent).toContain('Accounts Receivable');
    expect(node.textContent).not.toContain('Accounts Payable');
    await act(async () => root?.unmount());
    routes({ '/api/finance/workspace': status(503), '/api/finance/planning/ar/collections': AR,
      '/api/finance/planning/ap': { ...AP, open_total: null } });
    node = await render();
    expect(node.textContent).toContain('could not be read right now');
    expect(node.textContent).not.toContain('USD 350.49');
  });

  it('asks for nothing when the person has no finance access', async () => {
    routes({ '/api/finance/workspace': status(403) });
    const node = await render();
    expect(mocks.get).toHaveBeenCalledTimes(1);
    expect(node.querySelector('[role="alert"]')).not.toBeNull();
  });

  it('warns when records were left out of a total', async () => {
    routes({ '/api/finance/workspace': status(503), '/api/finance/planning/ar/collections': AR,
      '/api/finance/planning/ap': { ...AP, open_total: '0.00', exceptions: ['bills_skipped_invalid'] } });
    const node = await render();
    const card = (name: string) => node.querySelector(`[aria-label="${name}"]`)?.textContent;
    expect(card('Accounts Payable')).toContain('Some records could not be included');
    expect(card('Accounts Receivable')).not.toContain('Some records could not be included');
  });

  it('gives accounting staff the totals without a link they cannot open', async () => {
    mocks.role = 'accounting';
    routes({ '/api/finance/workspace': status(503), '/api/finance/planning/ar/collections': AR, '/api/finance/planning/ap': AP });
    const node = await render();
    expect(node.textContent).toContain('USD 1,860.49');
    expect(node.querySelectorAll('a')).toHaveLength(0);
  });

  it('groups digits without changing the amount', () => {
    expect(['0.00', '999.10', '1000.00', '-1234567.89'].map(groupDigits)).toEqual(['0.00', '999.10', '1,000.00', '-1,234,567.89']);
  });
});
