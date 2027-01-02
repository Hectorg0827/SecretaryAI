import { MemoryRouter } from 'react-router-dom';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { Simulate } from 'react-dom/test-utils';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../../lib/api';
import { FieldDesk } from './FieldDesk';
import { byMonth, niceTop } from './fieldCharts';

let root: Root | undefined;
let el: HTMLDivElement;
const flush = async () => { for (let i = 0; i < 6; i += 1) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };
const line = { sku: 'LF', name: 'La Fuerza', quantity: '2', price: '50', amount: '100', supplier: 'Acme', product: 'Vermouth', package: '750ml', image: null };
const account = (id: string, name: string, mine: boolean) => ({
  id, name, mine, phone: '', email: '', balance: 100, rep: mine ? 'me' : 'other', permit: '', expiry: '', days: null, license_type: '',
  partial: false, products: [{ sku: 'LF', name: 'La Fuerza', last: '2026-12-01', previous: 2, ytd: 9, invoice: 'i-' + id }],
});
const invoice = (id: string, due: string, balance: number) => ({
  id: 'i-' + id, number: '1', customer: id, invoice_date: '2026-12-01', due_date: due, total_amount: 100, balance_due: balance, lines: [line], line_items_observed: true,
});
const DESK = {
  prospecting_enabled: true,
  accounts: [account('a', 'ABC Liquors', true), account('b', 'Bay Wines', false)],
  invoices: [invoice('a', '2026-12-20', 100), invoice('b', '2027-01-02', 40)],
  older: [], complete: true, today: '2026-12-30', owner: false, staff: { me: 'Ana', other: 'Ben' }, paths: {},
};
const show = async (desk: object = DESK) => {
  vi.spyOn(api, 'get').mockImplementation(async (url: string) => (url === '/api/field/desk' ? desk :
    url.includes('/catalog/') ? {products:[{id:'LF', sku:'LF', name:'La Fuerza', package:'750ml', image:'/products/lf.png', units_per_case:12, case_price:'50', distributor_on_hand:'0'}]} :
    url.includes('/movement/') ? {} : []) as never);
  await act(async () => { root?.render(<MemoryRouter><FieldDesk /></MemoryRouter>); });
  await flush();
};
const button = (text: string) => {
  const found = Array.from(el.querySelectorAll('button')).find((b) => b.textContent?.trim().startsWith(text));
  if (!found) throw new Error(`no button ${text}`);
  return found;
};
const press = async (text: string) => { await act(async () => { button(text).click(); }); await flush(); };
const write = async (text: string) => {
  const box = el.querySelector<HTMLTextAreaElement>('textarea[placeholder^="Visit notes"]')!;
  await act(async () => { box.value = text; Simulate.change(box); });
};

beforeEach(() => { el = document.createElement('div'); document.body.appendChild(el); root = createRoot(el); });
afterEach(async () => { await act(async () => root?.unmount()); el.remove(); vi.restoreAllMocks(); });

describe('month totals', () => {
  it('keeps the selected amount visible after a touch leaves the chart', async () => {
    await show();
    const bar = el.querySelector<HTMLButtonElement>('button[aria-label^="December 2026"]')!;
    await act(async () => bar.click());
    const leave = async (pointerType: string) => {
      const event = Object.assign(new MouseEvent('pointerout', { bubbles: true }), { pointerType });
      await act(async () => { bar.dispatchEvent(event); });
    };
    await leave('touch');
    expect(bar.textContent).toContain('$200.00');
    await leave('mouse');
    expect(bar.textContent).not.toContain('$200.00');
  });
  it('covers twelve months across a new year, in exact cents', () => {
    const rows = byMonth([{ invoice_date: '2026-02-01', total_amount: 0.1 }, { invoice_date: '2026-02-28', total_amount: 0.2 }, { invoice_date: '2025-02-28', total_amount: 9 }], '2027-01-05');
    expect(rows.map((r) => r.key)).toEqual(['2026-02', '2026-03', '2026-04', '2026-05', '2026-06', '2026-07', '2026-08', '2026-09', '2026-10', '2026-11', '2026-12', '2027-01']);
    expect(rows[0].total).toBe(0.3);
    expect([niceTop(0), niceTop(99), niceTop(1200), niceTop(4100)]).toEqual([1, 100, 2000, 5000]);
  });
});

describe('field sales', () => {
  it('puts every unpaid invoice in one group and opens the group when pressed', async () => {
    await show();
    await press('Money owed');
    expect(button('1–30 days late').textContent).toContain('$100.00');
    expect(button('Due within 7 days').textContent).toContain('$40.00');
    await press('1–30 days late');
    expect(el.textContent).toContain('ABC Liquors');
    expect(el.textContent).not.toContain('Bay Wines');
  });

  it('shows the month total in the chart and in the number list', async () => {
    await show();
    expect(el.querySelector('[aria-label="December 2026 so far: $200.00"]')).toBeTruthy();
    expect(el.querySelector('table')?.textContent).toContain('December 2026 so far$200.00');
    expect(el.textContent).toContain('1 customer to call');
  });

  it('keeps older unpaid invoices in the totals and says when they could not be read', async () => {
    await show({ ...DESK, older: [{ ...invoice('a', '2026-01-01', 25.1), id: 'old', lines: [] }] });
    await press('Money owed');
    expect(button('Over 60 days late').textContent).toContain('$25.10');
    await act(async () => root?.unmount());
    root = createRoot(el);
    await show({ ...DESK, complete: false });
    expect(el.textContent).toContain('Older unpaid invoices could not be read');
  });

  it('opens a supplier down to the customers who bought', async () => {
    await show();
    await press('Products');
    for (const step of ['Acme', 'Vermouth', '750ml']) { expect(button(step).textContent).toContain('$200.00'); await press(step); }
    expect(el.textContent).toContain('Customers who bought this');
    expect(button('ABC Liquors').textContent).toContain('$100.00');
  });

  it('hides the team setup from everyone but the owner', async () => {
    await show();
    expect(() => button('Team')).toThrow();
    await act(async () => root?.unmount());
    root = createRoot(el);
    await show({ ...DESK, owner: true });
    expect(button('Team')).toBeTruthy();
  });

  it('saves independent inventory with explicit zero, retries with the same ID and never creates an order', async () => {
    await show(); await press('Customers'); await press('ABC Liquors');
    const post = vi.spyOn(api, 'post').mockRejectedValueOnce(new Error('Connection lost.')).mockResolvedValue({ saved: true });
    await write('Needs a display');
    const shelf = el.querySelector<HTMLInputElement>('[aria-label="Shelf units, La Fuerza"]')!;
    await act(async () => { shelf.value = '0'; Simulate.change(shelf); });
    await press('Save visit only');
    expect(el.textContent).toContain('Connection lost. Your counts are still here.');
    expect(shelf.value).toBe('0');
    await press('Save visit only');
    const bodies = post.mock.calls.map(c=>c[1] as {id:string;counts:{shelf_units:number;backroom_units:null}[]});
    expect(bodies[0].id).toBe(bodies[1].id);
    expect(bodies[1].counts[0].shelf_units).toBe(0);
    expect(bodies[1].counts[0].backroom_units).toBeNull();
    expect(post.mock.calls.every(c=>String(c[0]).includes('/visit/'))).toBe(true);
    expect(el.textContent).toContain('No order was sent.');
    await press('Start another visit');
    expect(el.querySelector<HTMLTextAreaElement>('textarea')!.value).toBe('');
    expect(el.querySelector<HTMLInputElement>('[aria-label="Shelf units, La Fuerza"]')!.value).toBe('');
  });

  it('retains the full order as a backorder when distributor stock is zero', async () => {
    await show(); await press('Customers'); await press('ABC Liquors');
    const match = {customer:{name:'ABC Liquors'}, lines:[{n:0,item_name:'La Fuerza',qty:'3',amount:'150'}], problems:[], ready:true,total:'150'};
    const warnings = ['La Fuerza: 3 cases potentially backordered; full request retained'];
    const post = vi.spyOn(api,'post').mockResolvedValueOnce({saved:true})
      .mockResolvedValueOnce({sent:false,match,warnings,stock:[]}).mockResolvedValueOnce({sent:true,match,warnings,stock:[]});
    await write('Customer needs product');
    await press('Save & take order');
    const input = el.querySelector<HTMLInputElement>('[aria-label="Order cases, La Fuerza"]')!;
    await act(async()=>{input.value='3';Simulate.change(input);});
    expect(el.textContent).toContain('3 potential backorder');
    await press('Review order');
    expect(el.textContent).toContain('3 cases potentially backordered');
    await press('Send full request');
    const requests = post.mock.calls.filter(c=>String(c[0]).includes('/order/')).map(c=>c[1] as {id:string;lines:{cases:number}[];send:boolean});
    expect(requests.map(r=>r.lines[0].cases)).toEqual([3,3]);
    expect(requests[0].id).toBe(requests[1].id);
    expect(requests[1].send).toBe(true);
  });

  it('reserves a product image and expands the sell sheet', async()=>{
    await show(); await press('Customers'); await press('ABC Liquors');
    const open = el.querySelector<HTMLButtonElement>('[aria-label="Expand sell sheet: La Fuerza"]')!;
    await act(async()=>open.click());
    expect(el.querySelector('dialog img')?.getAttribute('src')).toContain('/products/lf.png');
    await act(async()=>el.querySelector<HTMLButtonElement>('[aria-label="Close sell sheet"]')?.click());
    expect(el.querySelector('dialog')).toBeNull();
  });

  it('repeats the last order, closes the old follow-up and leaves a new one', async () => {
    await show();
    vi.mocked(api.get).mockImplementation(async (path: string) => (path.includes('/visit/')
      ? [{ id: 'v1', created_at: '2026-12-01T10:00:00Z', data: { notes: '', counts: [], follow_up: 'Bring the price' } }]
      : path.includes('/catalog/') ? { products: [{ id: 'LF', sku: 'LF', name: 'La Fuerza', case_price: '50', distributor_on_hand: '9' }] } : {}) as never);
    await press('Customers'); await press('ABC Liquors');
    expect(el.textContent).toContain('Follow up from last time: Bring the price');
    const post = vi.spyOn(api, 'post').mockResolvedValue({ saved: true });
    await act(async () => el.querySelector<HTMLInputElement>('input[type=checkbox]')!.click());
    const next = el.querySelector<HTMLInputElement>('#visit-next')!;
    await act(async () => { next.value = 'Tasting'; Simulate.change(next); });
    await press('Save & take order');
    expect(post.mock.calls[0][1]).toMatchObject({ follow_up: 'Tasting', follow_up_done: 'v1' });
    await press('Same as last order');
    expect(el.querySelector<HTMLInputElement>('[aria-label="Order cases, La Fuerza"]')!.value).toBe('2');
  });

  it('lets a rep record visits only for their own customer', async () => {
    await show();
    await press('Customers');
    await press('Bay Wines');
    expect(el.querySelector('textarea')).toBeNull();
    expect(() => button('Save visit')).toThrow();
  });

  it('says why it could not load', async () => {
    vi.spyOn(api, 'get').mockRejectedValue(new Error('Some invoices could not be read, so nothing is shown'));
    await act(async () => { root?.render(<MemoryRouter><FieldDesk /></MemoryRouter>); });
    await flush();
    expect(el.querySelector('[role=alert]')?.textContent).toContain('Some invoices could not be read');
  });
});

describe('prospecting intelligence', () => {
  it('keeps core accounts available with discovery switched off', async () => {
    await show({ ...DESK, prospecting_enabled: false });
    expect(el.textContent).not.toContain('Prospecting');
    expect(el.textContent).not.toContain('Nearby');
    await press('Customers'); await press('ABC Liquors');
    expect(el.textContent).not.toContain('Find product opportunities');
  });
  it('shows nearby leads only after location consent and saves a self-owned follow-up', async () => {
    const original = Object.getOwnPropertyDescriptor(navigator, 'geolocation');
    Object.defineProperty(navigator, 'geolocation', { configurable: true, value: {
      getCurrentPosition: vi.fn((success: (value: unknown) => void) => success({ coords: { latitude: 40.712312, longitude: -73.987654 } })),
    } });
    try {
      await show();
      const get = vi.mocked(api.get);
      get.mockResolvedValueOnce({
        sources: { NY: {status:'available',as_of:null,note:'Official NY feed'}, NJ:{status:'unavailable',as_of:null,note:'No verified report'} },
        items: [{ state:'NY',permit:'123',name:'New Corner Wines',street:'1 Main St',city:'Town',zip:'11001',category:'Package retail',license_type:'LIQUOR STORE',expiry:'2027-06-01',miles:0.4,source_date:null }],
        reason:null,
      });
      await press('Prospecting');
      expect(get.mock.calls.some(c => String(c[0]).includes('/prospects'))).toBe(false);
      await press('Find prospects near me');
      expect(get.mock.calls.some(c => String(c[0]).includes('lat=40.712&lon=-73.988'))).toBe(true);
      expect(el.textContent).toContain('New Corner Wines');
      expect(el.textContent).toContain('NJ · unavailable');
      await press('Create action plan');
      const date = el.querySelector<HTMLInputElement>('input[type=date]')!;
      await act(async () => { date.value = '2027-01-04'; Simulate.change(date); });
      const post = vi.spyOn(api,'post').mockResolvedValue({ id:'task' });
      await press('Save to My Tasks');
      expect(post).toHaveBeenCalledWith('/api/workspace/tasks', expect.objectContaining({title:'Prospect: New Corner Wines'}));
      expect(el.textContent).toContain('Action plan saved to My Tasks.');
    } finally {
      if (original) Object.defineProperty(navigator,'geolocation',original);
      else Reflect.deleteProperty(navigator,'geolocation');
    }
  });
});

describe('team performance', () => {
  it('does not fetch team results for a frontline rep', async () => {
    await show();
    expect(el.textContent).not.toContain('Performance');
    expect(vi.mocked(api.get).mock.calls.some(([url]) => url.includes('team-performance'))).toBe(false);
  });

  it('shows team attainment and opens only the selected rep’s customers', async () => {
    await show({ ...DESK, team_performance: true });
    const goal = { unit: 'cases', target: 100, actual: '40', remaining: '60', percent: 40 };
    vi.mocked(api.get).mockResolvedValueOnce({
      through: '2027-01-20', sales: '9007199254740993.07', currency: 'USD',
      source_system: 'quickbooks_online', source_observed_at: '2027-01-20T15:15:00Z', accounting_reconciled: false, assigned: 2, ordered: 1, goals: [{ ...goal, reps: 1 }],
      rows: [{ id: 'me', name: 'Ana', assigned: 2, ordered: 1, goal, gap: '-5', sales: '300', cases: '40', late: 1 }],
    });
    await press('Performance');
    expect(el.textContent).toContain('QuickBooks Online');
    expect(el.textContent).toContain('Pending accounting reconciliation');
    expect(el.textContent).toContain('9,007,199,254,740,993.07');
    expect(el.textContent).toContain('40%');
    expect(el.textContent).toContain('5 behind pace');
    expect(el.textContent).toContain('60 remaining');
    await press('View customers');
    expect(el.textContent).toContain('ABC Liquors');
    expect(el.textContent).not.toContain('Bay Wines');
  });
});
