import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { supplierOrders, type OrderCheck, type SupplierOrder, type SupplierOrdersData } from '../lib/supplierOrders';
import { SupplierOrders } from './SupplierOrders';

let root: Root | undefined;
let box: HTMLDivElement;
const flush = async () => { for (let i = 0; i < 6; i += 1) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };
const button = (text: string) => [...box.querySelectorAll('button')].find((b) => b.textContent === text) as HTMLButtonElement;
const click = async (text: string) => { await act(async () => { button(text).click(); }); await flush(); };
afterEach(() => { act(() => root?.unmount()); box?.remove(); vi.restoreAllMocks(); });

const result: OrderCheck = {
  supplier: { status: 'matched', id: '31', name: 'Santo Faro', note: '', currency: 'USD', email: 'v@faro.example', candidates: [] }, problems: [], ready: true, total: '7500.00', wanted_by: '', note: '',
  lines: [{ n: 0, asked: 'gold 1.75', status: 'matched', item_id: '0', item_name: 'Santo Faro Rum Gold 6x1.75L', sku: 'SF', qty: '120', cost: '62.50', last_cost: '62.50', amount: '7500.00', issues: [], can_confirm: false, candidates: [] }],
};
const order: SupplierOrder = { id: 'o1', number: 'PO-1', typed_text: 'x', result, status: 'review', supplier: null, sent_to: null, qb_po_number: null, qb_note: '', sent_on: null, expected_by: null, received_on: null, reminders: 0, created_at: '2026-12-30T10:00:00Z', total: null };
const show = async (one: Partial<SupplierOrder>, over: Partial<SupplierOrdersData> = {}) => {
  vi.spyOn(supplierOrders, 'list').mockResolvedValue({ orders: [{ ...order, ...one }], done: [], settings: { send_on: true, proforma_days: 5 }, sending: { on: true, why: '' }, today: '2026-12-30', ...over });
  vi.spyOn(supplierOrders, 'suppliers').mockResolvedValue({ suppliers: [] });
  box = document.createElement('div'); document.body.appendChild(box); root = createRoot(box);
  await act(async () => { root?.render(<SupplierOrders />); }); await flush();
};

describe('supplier orders', () => {
  it('one press approves exactly the supplier, total and address on the screen', async () => {
    await show({});
    const approve = vi.spyOn(supplierOrders, 'approve').mockResolvedValue({ sent: true, number: 'PO-1', to: 'v@faro.example', note: '' });
    await click('Approve and send $7,500.00');
    expect(approve).toHaveBeenCalledWith('o1', '31', '7500.00', 'v@faro.example');
    expect(box.querySelector('[role=status]')?.textContent).toContain('PO-1');
  });
  it('cannot be approved while something is open or sending is off', async () => {
    await show({ result: { ...result, ready: false, problems: ['gold 1.75: Enter the number of cases'] } });
    expect(button('Approve and send $7,500.00').disabled).toBe(true);
    act(() => root?.unmount());
    await show({}, { sending: { on: false, why: 'Switched off' } });
    expect(button('Approve and send $7,500.00').disabled).toBe(true);
    expect(box.textContent).toContain('Switched off');
  });
  it('says plainly when it did not finish', async () => {
    await show({ status: 'failed', supplier: 'Santo Faro', sent_to: 'v@faro.example', total: '7500.00', qb_note: 'QuickBooks did not answer' });
    vi.spyOn(supplierOrders, 'approve').mockResolvedValue({ sent: false, note: 'It stopped' });
    await click('Continue sending $7,500.00');
    expect(box.querySelector('[role=alert]')?.textContent).toBe('It stopped');
  });
  it('shows a late proforma and writes a follow-up that waits for approval', async () => {
    await show({ status: 'sent', supplier: 'Santo Faro', sent_on: '2026-12-20', expected_by: '2026-12-25', sent_to: 'v@faro.example', total: '7500.00' });
    expect(box.textContent).toContain('Proforma is late');
    const write = vi.spyOn(supplierOrders, 'followUp').mockResolvedValue({});
    await click('Write a follow-up');
    expect(write).toHaveBeenCalledWith('o1');
    expect(box.textContent).toContain('Pending Approvals');
  });
});
