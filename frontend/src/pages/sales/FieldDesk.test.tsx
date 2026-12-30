import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { Simulate } from 'react-dom/test-utils';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../../lib/api';
import { FieldDesk } from './FieldDesk';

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
  accounts: [account('a', 'ABC Liquors', true), account('b', 'Bay Wines', false)],
  invoices: [invoice('a', '2026-12-20', 100), invoice('b', '2027-01-02', 40)],
  older: [], complete: true, today: '2026-12-30', owner: false, staff: { me: 'Ana', other: 'Ben' }, paths: {},
};
const show = async (desk: object = DESK) => {
  vi.spyOn(api, 'get').mockImplementation(async (url: string) => (url === '/api/field/desk' ? desk : []) as never);
  await act(async () => { root?.render(<FieldDesk />); });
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

describe('field sales', () => {
  it('separates past due money from money due soon', async () => {
    await show();
    await press('My AR');
    expect(button('Past due').textContent).toContain('$100.00');
    expect(button('Next 7 days').textContent).toContain('$40.00');
    await press('Past due');
    expect(el.textContent).toContain('ABC Liquors');
    expect(el.textContent).not.toContain('Bay Wines');
  });

  it('hides the team setup from everyone but the owner', async () => {
    await show();
    expect(() => button('Team')).toThrow();
    await act(async () => root?.unmount());
    root = createRoot(el);
    await show({ ...DESK, owner: true });
    expect(button('Team')).toBeTruthy();
  });

  it('keeps the notes and the same visit when a save fails, then starts fresh', async () => {
    await show();
    await press('ABC Liquors');
    const post = vi.spyOn(api, 'post').mockRejectedValueOnce(new Error('Connection lost.')).mockResolvedValue({ saved: true });
    await write('Needs a display');
    const order = el.querySelectorAll<HTMLInputElement>('input[type=number]')[1];
    await act(async () => { order.value = '3'; Simulate.change(order); });
    await press('Save visit');
    expect(el.textContent).toContain('Connection lost. Your notes are still here.');
    expect(el.querySelector('textarea')!.value).toBe('Needs a display');
    await press('Save visit');
    const ids = () => post.mock.calls.map((c) => (c[1] as { id: string }).id);
    expect(ids()[0]).toBe(ids()[1]);
    expect(el.textContent).toContain('Visit saved. No order was sent.');
    expect(el.querySelector('textarea')!.value).toBe('');
    expect(el.querySelectorAll<HTMLInputElement>('input[type=number]')[1].value).toBe('3');
    await write('Second stop');
    await press('Save visit');
    expect(ids()[2]).not.toBe(ids()[0]);
  });

  it('lets a rep record visits only for their own customer', async () => {
    await show();
    await press('Bay Wines');
    expect(el.querySelector('textarea')).toBeNull();
    expect(() => button('Save visit')).toThrow();
  });

  it('says why it could not load', async () => {
    vi.spyOn(api, 'get').mockRejectedValue(new Error('Some invoices could not be read, so nothing is shown'));
    await act(async () => { root?.render(<FieldDesk />); });
    await flush();
    expect(el.querySelector('[role=alert]')?.textContent).toContain('Some invoices could not be read');
  });
});
