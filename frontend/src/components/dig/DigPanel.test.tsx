import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api } from '../../lib/api';
import { centsText, digLink, nextKind, readPlace, rowsOf, writePlace, type Detail } from '../../lib/dig';
import { setRole } from '../logistics/logisticsTestHarness';
import { DigPanel } from './DigPanel';

const DATA: Detail = {
  period: { start: '2026-12-01', end: '2026-12-31' }, scope: 'all_accounts', invoices_invalid: 0,
  reps: [{ key: 'name:Elena Ruiz', name: 'Elena Ruiz' }, { key: '', name: 'Unassigned' }],
  accounts: [{ key: 'c1', name: 'Dyckman Express', state: 'NY', territory: '' }, { key: 'c2', name: 'Bodega', state: 'NJ', territory: '' }],
  items: [{ key: 'w', name: 'La Fuerza 750', brand: 'La Fuerza', sku: 'LF' }, { key: 'r', name: 'Ron', brand: '', sku: '' }],
  documents: [
    { key: '1', date: '2026-12-05', account: 0, rep: 0, kind: 'invoice', number: '1042', due: '2027-01-04', total: '110.00', tax: '9.90', balance: '110.00' },
    { key: 'credit:2', date: '2026-12-09', account: 0, rep: 0, kind: 'credit', number: 'CM-1' },
    { key: '3', date: '2026-12-07', account: 1, rep: 1, kind: 'invoice', number: null, balance: '0.00' }],
  lines: [[0, 0, 7010, '5'], [0, 1, 3000, '1'], [1, 0, -1000, '-1'], [2, 0, 20, '2']],
};

let root: Root; let box: HTMLDivElement; let where = '';
const Where = () => { const l = useLocation(); where = l.pathname + l.search; return null; };
const wait = async () => { for (let i = 0; i < 5; i += 1) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };
async function mount(at: string, role = 'owner', data: unknown = DATA) {
  setRole(role);
  const get = vi.spyOn(api, 'get').mockImplementation(async () => { if (data instanceof Error) throw data; return data as never; });
  box = document.createElement('div'); document.body.append(box); root = createRoot(box);
  await act(async () => root.render(<MemoryRouter initialEntries={[at]}><Where /><DigPanel /></MemoryRouter>)); await wait();
  return get;
}
const press = async (text: string) => {
  const found = [...box.querySelectorAll('button')].find((b) => b.textContent?.includes(text));
  if (!found) throw new Error(`No button ${text}`);
  await act(async () => found.click()); await wait();
};
afterEach(() => { act(() => root?.unmount()); box?.remove(); vi.restoreAllMocks(); localStorage.clear(); });

describe('where the panel is', () => {
  it('survives the address, whatever is in a name', () => {
    const place = { start: '2026-12-01', end: '2026-12-31', steps: [{ kind: 'rep' as const, key: 'name:A~B & "C"=ñ' }, { kind: 'brand' as const, key: '' }], by: 'item' as const };
    expect(readPlace(writePlace(place))).toEqual(place);
    expect(readPlace(new URLSearchParams(digLink(place).slice(1)).get('see'))).toEqual(place);
    window.history.replaceState(null, '', '/?period=last_quarter');
    const kept = new URLSearchParams(digLink(place).slice(1));
    window.history.replaceState(null, '', '/');
    expect([kept.get('period'), readPlace(kept.get('see'))]).toEqual(['last_quarter', place]);
    for (const bad of [null, '', 'x~y', '2026-12-01']) expect(readPlace(bad)).toBeNull();
  });
});

describe('the arithmetic', () => {
  it('adds whole cents and never counts a credit as a sale', () => {
    expect(rowsOf(DATA, [], 'rep').map((r) => [r.name, r.cents, r.documents])).toEqual([['Elena Ruiz', 9010, 1], ['Unassigned', 20, 1]]);
    expect(rowsOf(DATA, [{ kind: 'rep', key: 'name=Elena Ruiz' }], 'document').map((r) => r.key)).toEqual(['credit:2', '1']);
    expect(rowsOf(DATA, [{ kind: 'rep', key: '' }], 'account').map((r) => r.name)).toEqual(['Bodega']);
    expect([centsText(123456789, 'en'), centsText(-5, 'en')]).toEqual(['$1,234,567.89', '−$0.05']);
  });
  it('goes rep, customer, invoice', () => {
    expect(nextKind([])).toBe('rep');
    expect(nextKind([], true)).toBe('account');
    expect(nextKind([{ kind: 'rep', key: 'x' }])).toBe('account');
    expect(nextKind([{ kind: 'rep', key: 'x' }, { kind: 'account', key: 'y' }])).toBe('document');
  });
});

describe('the panel', () => {
  it('goes from the total to the products on one invoice, reading QuickBooks once', async () => {
    const get = await mount('/sales-desk?tab=scorecards&see=2026-12-01~2026-12-31');
    expect(box.textContent).toContain('$90.30');
    await press('Elena Ruiz'); expect(box.textContent).toContain('$90.10');
    await press('Dyckman Express');
    expect(box.textContent).toContain('not fully paid');
    await press('Invoice 1042');
    for (const part of ['$100.10', 'La Fuerza 750', 'LF', '$70.10', '$110.00', 'Still owed']) expect(box.textContent).toContain(part);
    expect(get).toHaveBeenCalledTimes(1);
    expect(where).toContain('/sales-desk?tab=scorecards&see='); // the screen underneath never changed
    await press('Elena Ruiz'); // the trail goes back up
    expect(box.textContent).toContain('$90.10');
    await act(async () => { box.querySelector<HTMLButtonElement>('[aria-label="Close details"]')!.click(); }); await wait();
    expect(where).toBe('/sales-desk?tab=scorecards');
  });

  it('says it could not read, never zero', async () => {
    await mount('/?see=2026-12-01~2026-12-31', 'owner', new Error('down'));
    expect(box.querySelector('[role=alert]')?.textContent).toContain('does not mean they are zero');
    expect(box.textContent).not.toContain('$0');
  });

  it('shows a rep no other reps and no link to the company report', async () => {
    await mount('/?see=2026-12-01~2026-12-31', 'sales_rep', { ...DATA, scope: 'own_accounts' });
    expect([...box.querySelectorAll('[role=group] button')].map((b) => b.textContent)).not.toContain('Reps');
    expect(box.querySelector('a')).toBeNull();
    expect(box.textContent).toContain('Only your customers');
  });

  it('does not open for a role without sales', async () => {
    const get = await mount('/?see=2026-12-01~2026-12-31', 'warehouse');
    expect(box.textContent).toBe(''); expect(get).not.toHaveBeenCalled();
  });
});
