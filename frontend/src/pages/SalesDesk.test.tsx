import { act, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api } from '../lib/api';
import { checkBadge } from '../lib/salesOps';
import { CheckSummary, SalesDesk } from './SalesDesk';

let root: Root | undefined;
let container: HTMLDivElement | undefined;

function signIn(role: string) {
  const payload = btoa(JSON.stringify({ sub: 'u1', company_id: 'c1', role }));
  localStorage.setItem('secretary_token', 'header.' + payload + '.signature');
}

async function flush() {
  for (let i = 0; i < 10; i += 1) {
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
  }
}

async function mount(node: ReactNode) {
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => { root?.render(node); });
  await flush();
  return container;
}

afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  root = undefined;
  container?.remove();
  container = undefined;
  localStorage.clear();
  vi.restoreAllMocks();
});

const tabs = (el: HTMLElement) => Array.from(el.querySelectorAll('[role=tab]')).map((t) => t.textContent);

describe('SalesDesk', () => {
  it('shows a rep only sales tabs, never delivery planning', async () => {
    signIn('sales_rep');
    vi.spyOn(api, 'get').mockResolvedValue({ scorecards: [], rows: [], total_revenue: '0.00', basis: {} });
    const el = await mount(<SalesDesk />);
    expect(tabs(el)).not.toContain('Delivery Planning');
    expect(tabs(el)).toContain('Scorecards & Reports');
    expect(el.textContent).toContain('Your accounts');
  });

  it('back office sees the order desk but not rep scorecards', async () => {
    signIn('back_office');
    vi.spyOn(api, 'get').mockResolvedValue({ orders: [], counts: {} });
    const el = await mount(<SalesDesk />);
    expect(tabs(el)).toEqual(['Order Queue', 'Delivery Planning', 'Customer Service']);
    expect(el.textContent).toContain('Import from email');
  });

  it('renders scorecards with exact money strings and unknown margin', async () => {
    signIn('manager');
    vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
      if (path.includes('scorecards')) {
        return { basis: { margin: 'QuickBooks purchase cost' }, scorecards: [{
          rep_key: 'user:a', rep_label: 'Sam', revenue: '1234.50', cases: '10', accounts_ordering: 2,
          revenue_per_account: '617.25', new_accounts: 1, reactivations: 0, gross_margin: null,
          gross_margin_pct: null, margin_cost_coverage_pct: null, margin_complete: false, by_territory: [], by_state: [],
        }] };
      }
      return { rows: [], total_revenue: '1234.50', group_by: 'brand' };
    });
    const el = await mount(<SalesDesk />);
    expect(el.textContent).toContain('$1234.50');
    expect(el.textContent).toContain('$617.25');
    expect(el.textContent).toContain('unknown');
  });

  it('surfaces a source outage as an error, not empty data', async () => {
    signIn('owner');
    vi.spyOn(api, 'get').mockRejectedValue(new Error('QuickBooks sales history is unavailable'));
    const el = await mount(<SalesDesk />);
    expect(el.querySelector('[role=alert]')?.textContent).toContain('unavailable');
  });
});

describe('order check display', () => {
  it('never shows missing records as OK', async () => {
    expect(checkBadge('unknown').text).toBe('unknown — verify');
    const el = await mount(<CheckSummary check={{
      verdict: 'unknown', verdict_label: 'unknown — verify',
      customer_license: { status: 'unknown', label: 'unknown — verify', message: 'No customer licence on file for NY' },
      lines: [{ sku: 'W1', qty: '2', checks: { stock: { status: 'ok', label: 'ok', message: 'In stock' } } }],
    }} />);
    expect(el.textContent).toContain('unknown — verify');
    expect(el.textContent).not.toContain('OK to ship');
  });
});
