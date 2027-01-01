import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../lib/api';
import { orderRoute, pickBest, suggest, type PlanAccount } from '../lib/dayPlan';
import { useLanguageStore } from '../lib/i18n';
import { PlanDay } from './PlanDay';

const account = (id: string, more: Partial<PlanAccount> = {}): PlanAccount => ({ id, name: id, city: 'Queens', zip: '11001', point: null, score: 0,
  license_linked: false, past_due: null, due_soon: null, late: null, follow_up: null, last_note: null, ideas: [], ...more });
// About 0.7 miles for each 0.01 of latitude.
const A = account('Alpha', { point: [40.70, -73.9], score: 5, late: { days_since: 18, usual_days: 14 }, license_linked: true,
  follow_up: { id: 'v1', text: 'Bring the price', date: '2026-12-10' }, ideas: [{ item_id: 'rum', name: 'Rum', stores: 3 }, { item_id: 'gin', name: 'Gin', stores: 2 }] });
const B = account('Bravo', { point: [40.72, -73.9], score: 3, past_due: { amount: '1240.00', days: 12 } });
const C = account('Close', { point: [40.71, -73.9], score: 0 });
const FAR = account('Far', { point: [41.5, -73.9], score: 9, zip: '12000' });
const Z = account('Zip mate', { score: 2 });

describe('who to visit', () => {
  it('suggests by need first, then only who is close', () => {
    expect(suggest([C, B, A, FAR], []).map((n) => n.account.id)).toEqual(['Far', 'Alpha', 'Bravo']);
    const near = suggest([A, B, C, FAR, Z], [A]);
    expect(near.map((n) => n.account.id)).toEqual(['Bravo', 'Zip mate', 'Close']);
    expect(near[1].miles).toBeNull(); // same ZIP, place unknown: no invented distance
    expect(suggest([account('x', { zip: '' }), account('y', { zip: '' })], [account('y', { zip: '' })])).toEqual([]);
  });
  it('orders the route by the closest next stop and loses nobody', () => {
    expect(orderRoute([A, B, FAR, C, Z]).map((a) => a.id).slice(0, 5).sort()).toEqual(['Alpha', 'Bravo', 'Close', 'Far', 'Zip mate']);
    expect(orderRoute([A, B, C]).map((a) => a.id)).toEqual(['Alpha', 'Close', 'Bravo']);
    expect(pickBest([A, B, C, FAR]).map((a) => a.id)).toEqual(['Far', 'Alpha', 'Bravo']); // no reason to visit: not picked
  });
});

let root: Root, el: HTMLDivElement;
const flush = () => act(async () => { for (let i = 0; i < 12; i += 1) await Promise.resolve(); });
const button = (text: string) => [...document.querySelectorAll('button')].find((b) => (b.getAttribute('aria-label') ?? '').includes(text) || b.textContent?.includes(text))!;
const press = async (text: string) => { await act(async () => button(text).click()); await flush(); };
const lead = { state: 'NY', permit: '222', name: 'New Shop', street: '9 Main St', city: 'Queens', zip: '11001', license_type: 'LIQUOR STORE', miles: 0.4 };
let saved: unknown;
async function show(answers: Record<string, unknown> = {}) {
  vi.spyOn(api, 'get').mockImplementation(async (path: string) => {
    const key = path.split('?')[0].slice('/api/field/'.length);
    const value = { plan: { prospecting_enabled: true, accounts: [A, B, C, FAR], complete: true }, 'plan/today': { stops: null }, prospects: { items: [lead] },
      'catalog/Alpha': { products: [{ id: 'rum', name: 'Rum', package: '750 ml', units_per_case: 12, case_price: '108.00' }] }, ...answers }[key];
    if (value instanceof Error) throw value;
    return value as never;
  });
  await act(async () => { root.render(<MemoryRouter initialEntries={['/plan-day']}><Routes><Route path="/plan-day" element={<PlanDay />} /><Route path="/" element={<p>HOME</p>} /></Routes></MemoryRouter>); });
  await flush();
}

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  useLanguageStore.setState({ lang: 'en' });
  el = document.body.appendChild(document.createElement('div'));
  root = createRoot(el);
});
afterEach(async () => { await act(async () => root.unmount()); el.remove(); vi.restoreAllMocks(); });

describe('Plan my day', () => {
  it('goes from picking to preparing to a saved plan with one new place', async () => {
    const put = vi.spyOn(api, 'put').mockRejectedValueOnce(new Error('down')).mockImplementation(async (_p, body) => { saved = body; return { saved: true } as never; });
    await show();
    expect(button('Pick at least one stop').disabled).toBe(true);
    await press('Add Alpha');
    expect(el.textContent).toContain('Owes $1,240.00, 12 days late');
    expect(el.textContent).toContain('mi from Alpha');
    expect(button('Add Far')).toBeUndefined();
    await press('Add Bravo');
    await press('New Shop');
    await press('Get ready for 3 visits');
    expect(el.textContent).toContain('Bring the price');
    expect(el.textContent).toContain('3 of your other customers with the same license');
    await press('Try another');
    expect(el.textContent).toContain('Gin');
    await press('Try another');
    await press('See sell sheet');
    expect(document.querySelector('[role=dialog]')?.textContent).toContain('Made for Alpha');
    expect(document.querySelector('[role=dialog]')?.textContent).toContain('$108.00');
    await press('Close');
    await press('next stop');
    expect(el.textContent).toContain('Ask the owner to link');
    await press('Start my day');
    expect(el.textContent).toContain('Your plan was not saved.');
    await press('Start my day');
    expect(el.textContent).toBe('HOME');
    expect(put).toHaveBeenCalledTimes(2);
    expect((saved as { stops: unknown[] }).stops).toEqual([
      { type: 'account', id: 'Alpha', name: 'Alpha', follow_up: 'Bring the price', offer: 'Rum', done: false },
      { type: 'account', id: 'Bravo', name: 'Bravo', follow_up: 'Owes $1,240.00, 12 days late', offer: '', done: false },
      { type: 'prospect', id: 'NY:222', name: 'New Shop', address: '9 Main St, Queens, 11001', license_type: 'LIQUOR STORE', done: false }]);
  });

  it('keeps finished stops when the plan is changed later', async () => {
    vi.spyOn(api, 'put').mockImplementation(async (_p, body) => { saved = body; return { saved: true } as never; });
    await show({ 'plan/today': { stops: [{ type: 'account', id: 'Alpha', name: 'Alpha', follow_up: '', offer: '', done: true }] }, prospects: new Error('down') });
    await press('Get ready for 1 visit');
    await press('Start my day');
    expect((saved as { stops: { done: boolean }[] }).stops[0].done).toBe(true);
  });

  it('says when it could not read, and speaks Spanish', async () => {
    useLanguageStore.setState({ lang: 'es' });
    await show({ plan: new Error('down') });
    expect(el.textContent).toContain('No se pudieron leer sus clientes');
    expect(el.textContent).toContain('Planear mi día');
  });
});
