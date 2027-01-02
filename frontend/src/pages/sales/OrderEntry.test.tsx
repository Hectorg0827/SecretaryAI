import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { Simulate } from 'react-dom/test-utils';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api } from '../../lib/api';
import type { EntryOrder, OrderEntryData, OrderMatch } from '../../lib/salesOps';
import { pick } from '../../components/ui/pickerTestHelper';
import { OrderEntry } from './OrderEntry';

let root: Root | undefined;
let el: HTMLDivElement;
const flush = async () => { for (let i = 0; i < 8; i += 1) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };
const show = async (data: OrderEntryData) => {
  vi.spyOn(api, 'get').mockResolvedValue(data);
  el = document.createElement('div');
  document.body.appendChild(el);
  root = createRoot(el);
  await act(async () => { root?.render(<OrderEntry />); });
  await flush();
};
afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  el?.remove();
  vi.restoreAllMocks();
});
const button = (text: string) => {
  const found = Array.from(el.querySelectorAll('button')).find((b) => b.textContent === text);
  if (!found) throw new Error(`no button ${text}`);
  return found;
};
const press = async (text: string) => { await act(async () => { button(text).click(); }); await flush(); };

const line = (over: object) => ({
  n: 0, asked: 'la fuerza', status: 'matched' as const, note: '', item_id: '1', item_name: 'La Fuerza 12x750ml', sku: 'LF-750', qty: '5', unit: '',
  their_price: null, our_price: '120.00', price: '120.00', price_status: 'ok' as const, amount: '600.00', issues: [], candidates: [], ...over });
const MATCH: OrderMatch = {
  customer: { status: 'matched', customer_id: 'a1', name: 'ABC Liquors', address: '101-10 Liberty Ave, Queens, NY, 11417', asked: 'abc', note: '', candidates: [] },
  lines: [line({ n: 0, asked: 'la fuerza 1.5', item_name: 'La Fuerza 6x1.5L' }), line({ n: 1, status: 'assumed', issues: ['No size given: 750ml is the only size not already on this order'] })],
  problems: ['la fuerza: No size given'], ready: false, total: '600.00' };
const ORDER = {
  id: 'o1', source: 'email', source_ref: 'm1', account_ref: 'a1', account_name: 'ABC Liquors', ship_state: 'NY', requested_date: null, delivery_date: null,
  status: 'needs_review', hold_reason: '', lines: [], raw_excerpt: 'abc liquors 5 la fuerza', intake_warnings: [], check_result: null, match_result: MATCH,
  po_number: '77-A', notes: 'From: Sam', created_at: '2026-12-29T18:00:00Z', assigned_rep_id: 'r1', entry_state: 'none', check_back: 'confirmed', check_back_note: '',
} as EntryOrder;
const DESK: OrderEntryData = {
  orders: [ORDER], can_enter: true, can_edit_settings: false, next_collection: null, last_collected_at: null,
  settings: { collect_on: true, collect_times: ['13:00', '16:00'], send_desk_orders: false, send_rep_orders: false }, last_error: '', last_result: null };

describe('order entry', () => {
  it('shows the customer address, what was written, the real product, and asks about a filled-in size', async () => {
    await show(DESK);
    for (const text of ['ABC Liquors', '101-10 Liberty Ave', 'PO 77-A', 'Sales rep', 'Rep confirmed', 'LF-750', '1:00 PM and 4:00 PM', '1 to check', 'only size not already']) {
      expect(el.textContent).toContain(text);
    }
    expect(button('I typed it into QuickBooks').disabled).toBe(true);
    const post = vi.spyOn(api, 'post').mockResolvedValue({});
    await press('Yes');
    expect(post).toHaveBeenCalledWith('/api/sales-ops/order-entry/o1/review', { lines: { 1: { ok: true } } });
  });

  it('a different price must be picked by a person', async () => {
    const lines = [line({ price: null, amount: null, their_price: '110.00', price_status: 'differs', issues: ['The order says $110.00; our price is $120.00. Pick one'] })];
    await show({ ...DESK, orders: [{ ...ORDER, match_result: { ...MATCH, lines } }] });
    const post = vi.spyOn(api, 'post').mockResolvedValue({});
    await press('Use theirs $110.00');
    expect(post).toHaveBeenCalledWith('/api/sales-ops/order-entry/o1/review', { lines: { 0: { price: '110.00' } } });
  });

  it('a pasted message shows what was understood and sends exactly that', async () => {
    await show(DESK);
    const post = vi.spyOn(api, 'post').mockResolvedValueOnce({ sent: false, match: MATCH }).mockResolvedValueOnce({ sent: true, match: MATCH });
    const box = el.querySelector('textarea')!;
    box.value = 'abc liquors in ozone park 5 la fuerza';
    await act(async () => { Simulate.change(box); });
    await press('Read my order');
    expect(el.textContent).toContain('Is this right?');
    await press('Yes, send to order entry');
    expect(post.mock.calls[1][1]).toMatchObject({ send: true, source: 'phone', choices: { customer_id: 'a1', lines: { 0: { item_id: '1' }, 1: { item_id: '1' } } } });
    expect(el.textContent).toContain('Sent to order entry for ABC Liquors');
  });

  const REP: OrderEntryData = { orders: [], can_enter: false, can_edit_settings: false, next_collection: null, last_collected_at: null };
  const START = { customer: { id: 'a1', name: 'ABC Liquors', address: '101-10 Liberty Ave', phone: '555-0100', email: '' },
    products: [{ item_id: '1', name: 'La Fuerza 12x750ml', sku: 'LF-750', last_qty: '5', last_day: '2026-12-20', times: 4 },
      { item_id: '2', name: 'Malta Real 24x12oz', sku: '', last_qty: '3', last_day: '2026-11-02', times: 1 }],
    last_order: { day: '2026-12-20', lines: [{ item_id: '1', qty: '5' }] } };
  const serve = (start: unknown = START, main: OrderEntryData = REP) => vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
    if (path === '/api/pick/customers') return { items: [{ id: 'a1', name: 'ABC Liquors', city: 'Queens', state: 'NY' }, { id: 'h1', name: 'Hudson Vine', city: 'Hoboken', state: 'NJ' }] };
    if (path.endsWith('/order-entry/products')) return { items: [{ id: '1', name: 'La Fuerza 12x750ml', sku: 'LF-750' }, { id: '9', name: 'Cayo Gin 12x1L', sku: 'CG-1' }] };
    if (path.includes('/order-entry/customers/')) return start;
    return main;
  });
  const field = (label: string) => el.querySelector<HTMLInputElement>(`[aria-label="${label}"]`);

  it('a rep picks the customer, taps past products, searches for another and sends it', async () => {
    await show(REP);
    serve();
    expect(el.querySelector('textarea')).toBeNull();
    await pick(field('Customer'), 'abc queens');
    await flush();
    for (const text of ['101-10 Liberty Ave', '555-0100', 'last time 5 on', 'bought 4 times']) expect(el.textContent).toContain(text);
    expect(button('Send to order entry').disabled).toBe(true);
    await act(async () => { Array.from(el.querySelectorAll('button')).find((b) => b.textContent?.startsWith('Repeat last order'))!.click(); });
    await press('Add 3');
    await pick(field('Product'), 'cg-1');
    await flush();
    await act(async () => { field('One more Cayo Gin 12x1L')!.click(); });
    await act(async () => { field('Remove Malta Real 24x12oz')!.click(); });
    const post = vi.spyOn(api, 'post').mockRejectedValueOnce(new Error('Network')).mockResolvedValueOnce({ sent: true, match: MATCH });
    await press('Send to order entry');
    expect(el.textContent).toContain('Network');
    await press('Send to order entry');
    expect(post.mock.calls[1]).toEqual(['/api/sales-ops/order-entry/request', expect.objectContaining({ customer_id: 'a1', source: 'rep', send: true,
      items: [{ item_id: '1', qty: '5' }, { item_id: '9', qty: '2' }] })]);
    // The same order tried twice carries the same number, so it cannot arrive twice.
    expect((post.mock.calls[0][1] as { source_ref: string }).source_ref).toBe((post.mock.calls[1][1] as { source_ref: string }).source_ref);
    expect(el.textContent).toContain('Sent to order entry for ABC Liquors');
  });

  it('a history that could not be read is not shown as an empty one', async () => {
    await show(REP);
    serve({ ...START, products: null, last_order: null });
    await pick(field('Customer'), 'abc');
    await flush();
    expect(el.textContent).toContain('could not be read from QuickBooks');
    expect(el.textContent).not.toContain('Nothing bought');
  });

  it('the desk sees the full customer and corrects an order from the lists', async () => {
    const customer = { ...MATCH.customer, phone: '555-0100', email: 'abc@example.com' };
    const order = { ...ORDER, customer_rep: 'Sam', asked: { picked: true }, notes: 'Deliver after 3', match_result: { ...MATCH, customer } };
    await show({ ...DESK, orders: [order] });
    serve(START, { ...DESK, orders: [order] });
    for (const text of ['555-0100', 'abc@example.com', 'Sam', 'Deliver after 3']) expect(el.textContent).toContain(text);
    const post = vi.spyOn(api, 'post').mockResolvedValue({});
    await pick(field('Add a product to ABC Liquors'), 'cayo');
    await press('Add');
    expect(post).toHaveBeenLastCalledWith('/api/sales-ops/order-entry/o1/review', { add_item: { item_id: '9', qty: '1' } });
    await press('Change');
    await pick(field('Pick the product for la fuerza 1.5'), 'gin');
    await flush();
    expect(post).toHaveBeenLastCalledWith('/api/sales-ops/order-entry/o1/review', { lines: { 0: { item_id: '9' } } });
    await press('Change customer');
    await pick(field('Pick the customer'), 'hudson');
    await flush();
    expect(post).toHaveBeenLastCalledWith('/api/sales-ops/order-entry/o1/review', { customer_id: 'h1' });
  });

  it('another customer starts an empty order, and an order already received is never resent by itself', async () => {
    await show(REP);
    const get = serve();
    await pick(field('Customer'), 'abc');
    await flush();
    await press('Add 3');
    const post = vi.spyOn(api, 'post').mockRejectedValue(Object.assign(new Error('already received'), { status: 409 }));
    get.mockClear();
    await press('Send to order entry');
    expect(el.textContent).toContain('already received');
    expect(get).toHaveBeenCalledWith('/api/sales-ops/order-entry');
    await press('Send to order entry');
    const refs = post.mock.calls.map((c) => (c[1] as { source_ref: string }).source_ref);
    expect(refs[0]).not.toBe(refs[1]);
    await pick(field('Customer'), 'hudson');
    await flush();
    expect(el.textContent).toContain('Add products to start.');
  });

  it('one press enters ready orders only where the switch is on', async () => {
    const good = { ...MATCH, ready: true, problems: [], lines: [line({})] };
    const quickbooks = { desk: { on: true, why: '' }, rep: { on: false, why: 'off' } };
    const orders = [{ ...ORDER, match_result: good }, { ...ORDER, id: 'o2', assigned_rep_id: null, match_result: good }, { ...ORDER, id: 'o3', assigned_rep_id: null, match_result: good }];
    await show({ ...DESK, quickbooks, orders });
    expect(Array.from(el.querySelectorAll('button')).filter((b) => b.textContent === 'Enter in QuickBooks')).toHaveLength(2);
    const post = vi.spyOn(api, 'post').mockResolvedValue({});
    await press('Enter all 2 ready orders in QuickBooks');
    expect(post.mock.calls).toEqual([['/api/sales-ops/order-entry/o2/enter', { total: '600.00' }], ['/api/sales-ops/order-entry/o3/enter', { total: '600.00' }]]);
  });

  it('only a manager or owner can change the times', async () => {
    await show(DESK);
    expect(el.querySelector<HTMLInputElement>('[aria-label="Time 1"]')!.disabled).toBe(true);
    expect(el.textContent).toContain('A manager or the owner can change these.');
  });
});
