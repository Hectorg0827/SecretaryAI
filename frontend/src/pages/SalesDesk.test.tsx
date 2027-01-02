import { pick } from '../components/ui/pickerTestHelper';
import { act, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api } from '../lib/api';
import { useLanguageStore } from '../lib/i18n';
import { checkBadge, type ChannelSummary } from '../lib/salesOps';
import { ChannelBreakdown, CheckSummary, SalesDesk } from './SalesDesk';
import { Simulate } from 'react-dom/test-utils';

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

async function mount(node: ReactNode, at = '/sales-desk') {
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => { root?.render(<MemoryRouter initialEntries={[at]}>{node}</MemoryRouter>); });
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

  it('has no margin column for a rep', async () => {
    signIn('sales_rep');
    vi.spyOn(api, 'get').mockImplementation(async (path: string) => (path.includes('scorecards')
      ? { basis: {}, scorecards: [{ rep_key: 'user:u1', rep_label: 'Sam', revenue: '100.00', accounts_ordering: 1, revenue_per_account: '100.00', new_accounts: 0, reactivations: 0 }] }
      : { rows: [{ key: 'b', label: 'Brand', revenue: '100.00', share_pct: '100.0', accounts: 1 }], total_revenue: '100.00' }) as never);
    const el = await mount(<SalesDesk />, '/sales-desk?tab=scorecards');
    expect(el.textContent).toContain('$100.00');
    expect(el.textContent).not.toMatch(/margin|unknown/i);
  });

  it('opens on this month when Home links to it', async () => {
    signIn('sales_rep');
    vi.spyOn(api, 'get').mockResolvedValue({ scorecards: [], rows: [], total_revenue: '0.00', basis: {} });
    const el = await mount(<SalesDesk />, '/sales-desk?tab=scorecards&period=mtd');
    const period = el.querySelector<HTMLSelectElement>('[aria-label="Period"]')!;
    expect(period.value).toBe('mtd');
    expect(vi.mocked(api.get).mock.calls.some(([path]) => /scorecards\?start=\d{4}-\d{2}-01&end=/.test(String(path)))).toBe(true);
    // Dates can still be typed.
    await act(async () => { period.value = 'custom'; Simulate.change(period); });
    expect(el.querySelector<HTMLInputElement>('[aria-label="From"]')?.value).toMatch(/^\d{4}-\d{2}-01$/);
  });

  it('back office sees the order desk but not rep scorecards', async () => {
    signIn('back_office');
    vi.spyOn(api, 'get').mockResolvedValue({ orders: [], counts: {} });
    const el = await mount(<SalesDesk />);
    expect(tabs(el)).toEqual(['Order Entry', 'Order Queue', 'Delivery Planning', 'Customer Service']);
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

function setInput(el: HTMLElement, label: string, value: string) {
  const node = el.querySelector<HTMLInputElement>(`[aria-label="${label}"]`);
  if (!node) throw new Error(`missing input ${label}`);
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!;
  setter.call(node, value);
  node.dispatchEvent(new Event('input', { bubbles: true }));
}

const CUSTOMERS = [{ id: 'c1', name: 'Bar Uno', city: 'Bronx', state: 'NY', email: 'uno@x.co', rep: 'Elena Ruiz' }, { id: 'c2', name: 'Bar Dos', city: '', state: '', email: '', rep: '' }];

const ORDER = {
  id: 'o1', source: 'email', source_ref: 'm1', account_ref: '', account_name: '', ship_state: '',
  requested_date: null, delivery_date: null, hold_reason: '', raw_excerpt: 'Subject: PO', intake_warnings: [],
  lines: [{ sku: 'W1', qty: '5', unit_price: null, parsed_unverified: true }], check_result: null,
};

async function openOrders(role: string, order: Record<string, unknown>) {
  signIn(role);
  vi.spyOn(api, 'get').mockImplementation(async (path: string) => (path === '/api/pick/customers' ? { items: CUSTOMERS } : path.includes('/orders')
    ? { orders: [order], counts: {} }
    : { orders: [], scorecards: [], rows: [], total_revenue: '0.00', basis: {} }));
  const post = vi.spyOn(api, 'post').mockResolvedValue({});
  const el = await mount(<SalesDesk />);
  const tab = Array.from(el.querySelectorAll<HTMLButtonElement>('[role=tab]')).find((t) => t.textContent === 'Order Queue');
  await act(async () => { tab?.click(); });
  await flush();
  return { el, post };
}

describe('order queue review flows', () => {
  it('lets the desk confirm an imported email order through the confirm endpoint', async () => {
    const { el, post } = await openOrders('back_office', { ...ORDER, status: 'needs_review' });
    const form = el.querySelector('form[aria-label="Confirm order"]');
    expect(form).not.toBeNull();
    expect(el.querySelector<HTMLInputElement>('[aria-label="Line 1 product"]')?.value).toBe('W1');
    // The customer is found by name; the state comes with it.
    await pick(el.querySelector('[aria-label="Confirm customer"]'), 'uno');
    expect(el.querySelector<HTMLInputElement>('[aria-label="Confirm ship state"]')?.value).toBe('New York');
    await act(async () => { setInput(el, 'Line 1 price', '12.50'); });
    await act(async () => { Simulate.submit(form!); });
    await flush();
    expect(post).toHaveBeenCalledWith('/api/sales-ops/orders/o1/confirm', {
      account_ref: 'c1', account_name: 'Bar Uno', ship_state: 'NY',
      lines: [{ sku: 'W1', qty: '5', unit_price: '12.50' }],
    });
  });

  it('collects delivery details when approving a checked order', async () => {
    const checked = { ...ORDER, source: 'phone', status: 'checked', check_result: {
      verdict: 'ok', verdict_label: 'OK to ship', lines: [],
      customer_license: { status: 'ok', label: 'ok', message: 'ok' } } };
    const { el, post } = await openOrders('manager', checked);
    const approve = Array.from(el.querySelectorAll<HTMLButtonElement>('button')).find((b) => b.textContent === 'Approve…');
    await act(async () => { approve?.click(); });
    const form = el.querySelector('form[aria-label="Approve and schedule"]');
    expect(form).not.toBeNull();
    await act(async () => {
      setInput(el, 'Delivery date', '2026-12-30');
      setInput(el, 'Delivery zone', 'Z1');
      setInput(el, 'Latitude', '40.7');
      setInput(el, 'Longitude', '-74.0');
    });
    await act(async () => { Simulate.submit(form!); });
    await flush();
    expect(post).toHaveBeenCalledWith('/api/sales-ops/orders/o1/status', {
      status: 'approved', delivery_date: '2026-12-30', delivery_zone: 'Z1', lat: '40.7', lng: '-74.0',
    });
  });

  it('a sales rep gets no confirm or approve controls', async () => {
    const { el } = await openOrders('sales_rep', { ...ORDER, status: 'needs_review' });
    expect(el.querySelector('form[aria-label="Confirm order"]')).toBeNull();
  });
});

const SUMMARY: ChannelSummary = {
  channels: [
    { channel: 'on_premise', orders: 2, value: '10.29', cases: '6', lines: 4, unpriced_lines: 0, value_complete: true, share_pct: '29.2' },
    { channel: 'unassigned', orders: 1, value: '25.00', cases: '3', lines: 2, unpriced_lines: 1, value_complete: false, share_pct: '70.8' },
  ],
  total_value: '35.29', total_orders: 3, value_complete: false, excluded_orders: 1,
  basis: '', scope: 'all_orders', as_of: '2026-12-22T00:00:00Z',
};

describe('orders by channel', () => {
  afterEach(() => { useLanguageStore.setState({ lang: 'en' }); });

  it('shows exact per-channel values, the unassigned bucket and the unpriced note', async () => {
    const el = await mount(<ChannelBreakdown summary={SUMMARY} />);
    const text = el.textContent ?? '';
    expect(text).toContain('On-premise');
    expect(text).toContain('$10.29');
    expect(text).toContain('Unassigned');
    expect(text).toContain('$25.00 *');
    expect(text).toContain('$35.29');
    expect(text).toContain('1 line(s) without a price');
  });

  it('renders in Spanish and says when nothing could be calculated', async () => {
    useLanguageStore.setState({ lang: 'es' });
    const el = await mount(<ChannelBreakdown summary={SUMMARY} />);
    expect(el.textContent).toContain('Sin asignar');
    expect(el.textContent).toContain('Pedidos');
    await act(async () => root?.render(<ChannelBreakdown summary={null} failed />));
    expect(el.textContent).toContain('no se calculó nada');
  });

  it('sends the chosen channel on a new order and when re-tagging an order', async () => {
    signIn('back_office');
    vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
      if (path === '/api/pick/customers') return { items: CUSTOMERS };
      if (path.includes('/orders/by-channel')) return SUMMARY;
      if (path.includes('/orders')) return { orders: [{ ...ORDER, source: 'phone', status: 'new', account_name: 'Bar Uno', channel: null }], counts: {} };
      return { orders: [] };
    });
    const post = vi.spyOn(api, 'post').mockResolvedValue({});
    const el = await mount(<SalesDesk />);
    const queue = Array.from(el.querySelectorAll<HTMLButtonElement>('[role=tab]')).find((b) => b.textContent === 'Order Queue');
    await act(async () => { queue?.click(); });
    await flush();
    expect(el.textContent).toContain('Sales by channel');
    expect(el.textContent).toContain('$35.29');

    const choose = (label: string, value: string) => {
      const node = el.querySelector<HTMLSelectElement>(`select[aria-label="${label}"]`);
      if (!node) throw new Error(`missing select ${label}`);
      node.value = value;
      Simulate.change(node);
    };
    await act(async () => { choose('Channel: Bar Uno', 'retail_chain'); });
    await flush();
    expect(post).toHaveBeenCalledWith('/api/sales-ops/orders/o1/channel', { channel: 'retail_chain' });

    await pick(el.querySelector('[aria-label="Customer"]'), 'bar uno');
    await pick(el.querySelector('[aria-label="Product"]'), 'W1');
    await act(async () => {
      setInput(el, 'Cases', '2');
      choose('Channel (optional)', 'export');
    });
    const form = el.querySelector<HTMLInputElement>('[aria-label="Customer"]')!.closest('form')!;
    await act(async () => { Simulate.submit(form); });
    await flush();
    expect(post).toHaveBeenCalledWith('/api/sales-ops/orders', expect.objectContaining({
      account_ref: 'c1', channel: 'export', lines: [{ sku: 'W1', qty: '2', unit_price: null }],
    }));
  });
});
