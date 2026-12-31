import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { Simulate } from 'react-dom/test-utils';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api } from '../../lib/api';
import type { EntryOrder, OrderEntryData, OrderMatch } from '../../lib/salesOps';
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
  settings: { collect_on: true, collect_times: ['13:00', '16:00'], send_desk_orders: false, send_rep_orders: false, check_back_emails: false }, last_error: '', last_result: null };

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

  it('an order waiting for the rep says so, and the answer is shown', async () => {
    await show({ ...DESK, orders: [{ ...ORDER, check_back: 'asked', match_result: { ...MATCH, rep_wait: 'Waiting for the rep to confirm' } }] });
    expect(el.textContent).toContain('Rep asked');
    const post = vi.spyOn(api, 'post').mockResolvedValue({});
    await press('Do not wait');
    expect(post).toHaveBeenCalledWith('/api/sales-ops/order-entry/o1/review', { rep_ok: true });
    await press('Ask again');
    expect(post).toHaveBeenLastCalledWith('/api/sales-ops/order-entry/o1/ask-rep', {});
    expect(el.querySelector('[role=status]')?.textContent).toContain('Pending Approvals');
  });

  it('shows what the rep wrote when it is not a yes', async () => {
    await show({ ...DESK, orders: [{ ...ORDER, check_back: 'changed', check_back_note: 'make it 3', match_result: { ...MATCH, rep_wait: 'The rep asked for a change' } }] });
    expect(el.textContent).toContain('“make it 3”');
    expect(button('Done')).toBeTruthy();
  });

  it('a different price must be picked by a person', async () => {
    const lines = [line({ price: null, amount: null, their_price: '110.00', price_status: 'differs', issues: ['The order says $110.00; our price is $120.00. Pick one'] })];
    await show({ ...DESK, orders: [{ ...ORDER, match_result: { ...MATCH, lines } }] });
    const post = vi.spyOn(api, 'post').mockResolvedValue({});
    await press('Use theirs $110.00');
    expect(post).toHaveBeenCalledWith('/api/sales-ops/order-entry/o1/review', { lines: { 0: { price: '110.00' } } });
  });

  it('a rep sees what was understood and sends exactly that, with no prices or desk buttons', async () => {
    await show({ orders: [], can_enter: false, can_edit_settings: false, next_collection: null, last_collected_at: null });
    const post = vi.spyOn(api, 'post').mockResolvedValueOnce({ sent: false, match: MATCH }).mockResolvedValueOnce({ sent: true, match: MATCH });
    const box = el.querySelector('textarea')!;
    box.value = 'abc liquors in ozone park 5 la fuerza';
    await act(async () => { Simulate.change(box); });
    await press('Read my order');
    expect(el.textContent).toContain('Is this right?');
    expect(el.textContent).toContain('101-10 Liberty Ave');
    expect(el.textContent).not.toContain('$120.00');
    expect(el.textContent).not.toContain('Gather orders now');
    await press('Yes, send to order entry');
    expect(post.mock.calls[1][1]).toMatchObject({ send: true, source: 'rep', choices: { customer_id: 'a1', lines: { 0: { item_id: '1' }, 1: { item_id: '1' } } } });
    expect(el.textContent).toContain('Sent to order entry for ABC Liquors');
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
