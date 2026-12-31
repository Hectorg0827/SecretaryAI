import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { billBackRequests, type BillBackRequest, type RequestsData } from '../../lib/billBacks';
import { RequestsTab } from './RequestsTab';

let root: Root | undefined;
let box: HTMLDivElement;
const flush = async () => { for (let i = 0; i < 6; i += 1) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };
const button = (text: string) => [...box.querySelectorAll('button')].find((b) => b.textContent === text) as HTMLButtonElement;
const click = async (text: string) => { await act(async () => { button(text).click(); }); await flush(); };
afterEach(() => { act(() => root?.unmount()); box?.remove(); vi.restoreAllMocks(); });

const group = { supplier: 'Vinicola Norte', amount: '70.00', lines: 1, missing: ['Photos'], waived: [], questions: [], method: 'check' as const, send_to: 'ap@norte.example', ready: false };
const request: BillBackRequest = {
  id: 'r1', code: 'RB-0A0A0A0A', source: 'email', sender_name: 'Rosa', sender_email: 'rosa@x.example', subject: 'Bill back', raw_excerpt: 'hi', warnings: [], status: 'review', documents_asked_at: null,
  created_at: '2026-12-30T10:00:00Z', documents: [{ id: 'd1', file_name: 'claim.xlsx', kind: 'request', size_bytes: 9 }], claims: [], asked: {},
  result: { problems: [], groups: [group], start: '2026-12-01', end: '2026-12-09', total: '70.00', program: 'December tastings', lines: [{ n: 0, text: 'la fuerza', status: 'matched', note: '', supplier: 'Vinicola Norte', candidates: [], product: 'La Fuerza 12x750ml', cases: '10', amount: '70.00', account: 'Dyckman', invoice: '1201', date: '', issues: [] }] },
};
const data: RequestsData = { requests: [request], settings: { read_email: true, send_on: true, qb_account_id: '79' }, sending: { on: true, why: '' }, gathering: { collect_on: true, collect_times: ['13:00'] }, can_edit_settings: true };
const show = async (over: Partial<RequestsData> = {}) => {
  vi.spyOn(billBackRequests, 'list').mockResolvedValue({ ...data, ...over });
  vi.spyOn(billBackRequests, 'suppliers').mockResolvedValue({ suppliers: ['Vinicola Norte'] });
  box = document.createElement('div'); document.body.appendChild(box); root = createRoot(box);
  await act(async () => { root?.render(<RequestsTab />); }); await flush();
};

describe('new bill back requests', () => {
  it('shows the supplier found and asks for missing documents before anything can be sent', async () => {
    await show();
    expect(box.textContent).toContain('Still missing: Photos');
    expect(button('Approve and send $70.00').disabled).toBe(true);
    const ask = vi.spyOn(billBackRequests, 'ask').mockResolvedValue(request);
    await click('Write the email');
    expect(ask).toHaveBeenCalledWith('r1', 'Vinicola Norte', 'rosa@x.example');
    expect(box.textContent).toContain('Approve it there to send it');
  });

  it('one press approves exactly the amount and address on the screen', async () => {
    await show({ requests: [{ ...request, result: { ...request.result!, groups: [{ ...group, missing: [], ready: true }] } }] });
    const approve = vi.spyOn(billBackRequests, 'approve').mockResolvedValue({ claim_id: 'c', claim_number: 'BB-1', sent: true, invoice: '1050', to: 'ap@norte.example', note: '' });
    await click('Approve and send $70.00');
    expect(approve).toHaveBeenCalledWith('r1', 'Vinicola Norte', '70.00', 'ap@norte.example');
    expect(box.textContent).toContain('invoice 1050');
  });

  it('says plainly when it was not sent', async () => {
    await show({ requests: [{ ...request, result: { ...request.result!, groups: [{ ...group, missing: [], ready: true }] } }] });
    vi.spyOn(billBackRequests, 'approve').mockResolvedValue({ claim_id: 'c', claim_number: 'BB-1', sent: false, note: 'It stopped.' });
    await click('Approve and send $70.00');
    expect(box.querySelector('[role=alert]')?.textContent).toContain('BB-1 was not sent. It stopped.');
  });
});
