import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import { Simulate } from 'react-dom/test-utils';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { api } from '../lib/api';
import { useLanguageStore } from '../lib/i18n';
import { clearViewCache } from '../lib/viewCache';
import { Accounts } from './Accounts';

let root: Root, el: HTMLDivElement;
const flush = () => act(async () => { for (let i = 0; i < 12; i += 1) await Promise.resolve(); });
const row = (id: string, name: string, rep: string | null = null) => ({ id, name, email: '', phone: '', state: 'NY', health_status: 'unknown', health_score: 0,
  last_order_date: null, current_balance: null, avg_order_value: 0, assigned_rep: rep, assigned_rep_id: rep });
async function show(role = 'owner', known = true) {
  localStorage.setItem('secretary_token', `h.${btoa(JSON.stringify({ sub: 'u', company_id: 'c', role }))}.s`);
  vi.spyOn(api, 'get').mockImplementation(async (path: string) => (path.includes('reps/list') ? { reps: [{ id: 'Ana', name: 'Ana' }, { id: 'Ben', name: 'Ben' }] }
    : { accounts: [row('1', 'Alpha'), row('2', 'Bravo', 'Ben'), row('3', 'Charlie')], total: 3, reps_known: known }) as never);
  await act(async () => { root.render(<MemoryRouter><Accounts /></MemoryRouter>); });
  await flush();
}
const box = (label: string) => el.querySelector<HTMLInputElement>(`[aria-label="${label}"]`)!;
const tick = async (label: string) => { await act(async () => box(label).click()); await flush(); };
const press = async (text: string) => { await act(async () => [...el.querySelectorAll('button')].find((b) => b.textContent === text)!.click()); await flush(); };
const choose = async (label: string, value: string) => { const s = el.querySelector<HTMLSelectElement>(`[aria-label="${label}"]`)!; await act(async () => { s.value = value; Simulate.change(s); }); };

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  useLanguageStore.setState({ lang: 'en' });
  clearViewCache('accounts:list');
  el = document.body.appendChild(document.createElement('div')); root = createRoot(el);
});
afterEach(async () => { await act(async () => root.unmount()); el.remove(); localStorage.clear(); vi.restoreAllMocks(); });

it('gives many customers to one rep, and asks first when some belong to someone else', async () => {
  await show();
  const put = vi.spyOn(api, 'put').mockRejectedValueOnce(new Error('down')).mockResolvedValue({ count: 3, assigned_rep_id: 'Ana', assigned_rep: 'Ana' });
  await tick('Select all 3 shown');
  await choose('Give them to', 'Ana');
  await press('Assign');
  expect(put).not.toHaveBeenCalled();
  expect(el.textContent).toContain('1 of them already belong to another rep');
  await press('Yes, move them');
  expect(el.textContent).toContain('down');
  await press('Assign'); await press('Yes, move them');
  expect(put).toHaveBeenLastCalledWith('/api/accounts/reps/assign', { account_ids: ['1', '2', '3'], rep_id: 'Ana' });
  expect(el.textContent).toContain('3 given to Ana.');
  expect([...el.querySelectorAll('tbody tr')].every((r) => r.textContent?.includes('Ana'))).toBe(true);
});

it('changes only what is on the screen', async () => {
  await show();
  const put = vi.spyOn(api, 'put').mockResolvedValue({ count: 2, assigned_rep_id: 'Ana', assigned_rep: 'Ana' });
  await tick('Select all 3 shown');
  await choose('Filter by rep', 'none');
  expect(el.textContent).toContain('2 customers selected');
  await choose('Give them to', 'Ana');
  await press('Assign');
  expect(put).toHaveBeenCalledWith('/api/accounts/reps/assign', { account_ids: ['1', '3'], rep_id: 'Ana' });
});

it.each([['back_office', true], ['owner', false]])('offers no assignment to %s when reps known is %s', async (role, known) => {
  await show(role as string, known as boolean);
  expect(el.textContent).toContain('Alpha');
  expect(el.querySelector('input[type=checkbox]')).toBeNull();
});
