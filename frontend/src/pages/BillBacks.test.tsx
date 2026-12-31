import { act, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { Simulate } from 'react-dom/test-utils';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { billBacks, proofCsv, type FullClaim, type Ready, type Supplier } from '../lib/billBacks';
import { BillBacks } from './BillBacks';
import { SuppliersTab } from './billbacks/SuppliersTab';

let root: Root | undefined;
let box: HTMLDivElement;
const flush = async () => { for (let i = 0; i < 5; i += 1) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };
const mount = async (node: ReactNode) => { box = document.createElement('div'); document.body.appendChild(box); root = createRoot(box); await act(async () => { root?.render(node); }); await flush(); };
const button = (text: string) => [...box.querySelectorAll('button')].find((b) => b.textContent?.startsWith(text)) as HTMLButtonElement;
const click = async (text: string) => { await act(async () => { button(text).click(); }); await flush(); };
const field = (label: string) => [...box.querySelectorAll('label')].find((l) => l.textContent?.startsWith(label))!.querySelector('input,select') as HTMLInputElement;
const type = async (el: HTMLInputElement, value: string) => { await act(async () => { el.value = value; Simulate.change(el); }); };
beforeEach(() => vi.restoreAllMocks());
afterEach(() => { act(() => root?.unmount()); box?.remove(); });

const ready: Ready = { promotion_id: 'p1', name: 'Fall DA', supplier_ref: 'Bodega Sol', start_date: '2026-11-01', end_date: '2026-11-30', ended: true, claim_by: '2026-12-30', days_left: 6, amount: '100.00', cases: '40', why: null, can_bill: true, questions: [] };
const claim: FullClaim = {
  id: 'c1', claim_number: 'BB-AAAA0001', supplier_ref: 'Bodega Sol', title: 'Fall DA', period_start: '2026-11-01', period_end: '2026-11-30', settlement_method: 'credit', status: 'sent', claim_by: null, sent_on: '2026-12-01',
  expected_by: '2026-12-31', status_note: '', cases: '40', terms: '100% of the promotion ($2.5 per case)', proof_required: ['photos'], claimed_amount: '100.00', approved_amount: null, received_amount: '0.00', remaining: '100.00', days_late: 0,
  evidence: [{ invoice: '=HYPERLINK("x")', date: '2026-11-02', account: 'Bar "Uno"', product: 'Red', cases: '40', net_sales: '4000' }], letter: 'Please pay', contact_name: null, contact_email: 'ana@bodega.example', payments: [],
};
const list = { claims: [claim], owed: '100.00', late: 0, unclaimed: 1, can_edit: true, can_settle: true };
const supplier: Supplier = { supplier_ref: 'Luna', saved: true, ready: false, has_promotions: true, questions: ['Does it pay by credit or by check?'], pays_basis: 'per_case', pays_rate: '2' };

describe('Bill Backs', () => {
  it('bills a finished promotion with the amount worked out from sales', async () => {
    vi.spyOn(billBacks, 'list').mockResolvedValue({ ...list, claims: [] });
    vi.spyOn(billBacks, 'ready').mockResolvedValue({ ready: [ready], sales_read: true, can_edit: true });
    vi.spyOn(billBacks, 'read').mockResolvedValue({ ...claim, status: 'draft' });
    const create = vi.spyOn(billBacks, 'create').mockResolvedValue(claim);
    await mount(<BillBacks />);
    expect(box.textContent).toContain('$100.00');
    expect(box.textContent).toContain('6 days left');
    await click('Create bill back');
    expect(create).toHaveBeenCalledWith({ promotion_id: 'p1' });
  });

  it('asks instead of guessing when the arrangement is unknown', async () => {
    vi.spyOn(billBacks, 'list').mockResolvedValue({ ...list, claims: [] });
    vi.spyOn(billBacks, 'ready').mockResolvedValue({ ready: [{ ...ready, can_bill: false, amount: null, questions: ['Does it pay by credit or by check?'] }], sales_read: true, can_edit: true });
    vi.spyOn(billBacks, 'suppliers').mockResolvedValue({ suppliers: [supplier], quickbooks_read: true, can_edit: true });
    await mount(<BillBacks />);
    expect(button('Create bill back')).toBeUndefined();
    await click('Answer');
    expect(box.textContent).toContain('How each supplier pays');
  });

  it('records a QuickBooks credit only after the person confirms it', async () => {
    vi.spyOn(billBacks, 'list').mockResolvedValue(list);
    vi.spyOn(billBacks, 'ready').mockResolvedValue({ ready: [], sales_read: true, can_edit: true });
    vi.spyOn(billBacks, 'read').mockResolvedValue(claim);
    vi.spyOn(billBacks, 'payments').mockResolvedValue({ matches: [{ kind: 'credit', id: 'VC9', date: '2026-12-20', reference: 'CM-9', amount: '80.00', why: 'It names this claim', strong: true }] });
    const pay = vi.spyOn(billBacks, 'pay').mockResolvedValue({ status: 'part_paid' });
    await mount(<BillBacks />);
    await click('Open');
    expect(pay).not.toHaveBeenCalled();
    await click('Use this credit');
    await click('Record');
    expect(pay).toHaveBeenCalledWith('c1', { method: 'credit', amount: '80.00', reference: 'CM-9', received_on: '2026-12-20', final: false, quickbooks_id: 'VC9' });
    expect(box.textContent).toContain('Attach these yourself: photos');
  });

  it('changes only the detail that was edited', async () => {
    vi.spyOn(billBacks, 'suppliers').mockResolvedValue({ suppliers: [supplier], quickbooks_read: true, can_edit: true });
    const save = vi.spyOn(billBacks, 'saveSuppliers').mockResolvedValue({ saved: 1 });
    await mount(<SuppliersTab />);
    await click('Change');
    await type(field('Pays bill backs by'), 'check');
    await act(async () => { Simulate.submit(box.querySelector('form')!); });
    expect(save).toHaveBeenCalledWith(['Luna'], { settlement_method: 'check' });
  });

  it('hides editing from people who can only record payments', async () => {
    vi.spyOn(billBacks, 'suppliers').mockResolvedValue({ suppliers: [supplier], quickbooks_read: true, can_edit: false });
    await mount(<SuppliersTab />);
    expect(button('Change')).toBeUndefined();
    expect(button('Add a supplier')).toBeUndefined();
  });

  it('writes a proof list that is safe to open in Excel', () => {
    expect(proofCsv(claim).split('\r\n')[1]).toBe(`"'=HYPERLINK(""x"")",2026-11-02,"Bar ""Uno""","Red",40,4000`);
  });
});
