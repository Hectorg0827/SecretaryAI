import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import { api } from '../../lib/api';
import { allowedWidgets, cleanLayout, preferenceKey, ReportCommandCenter } from './ReportCommandCenter';
import { presetRange } from './salesReport';
import type { InsightModule } from './registry';
import type { Role } from '../../hooks/useAuth';

vi.mock('../../lib/api', () => ({ api: { get: vi.fn() } }));
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
const modules: InsightModule[] = [
  { meta: { slug: 'sales-report', title: 'Sales report', description: '', roles: ['owner', 'manager'], group: 'Growth' }, default: () => null },
  { meta: { slug: 'receivables', title: 'Receivables', description: '', roles: ['owner', 'manager'], group: 'Finance' }, default: () => null },
];
const jwt = (sub: string, company_id: string, role: string) => 'x.' + btoa(JSON.stringify({ sub, company_id, role })) + '.x';
let root: Root;
let container: HTMLDivElement;
beforeEach(() => {
  localStorage.clear(); vi.mocked(api.get).mockReset();
  container = document.createElement('div'); document.body.appendChild(container); root = createRoot(container);
});
afterEach(async () => { await act(async () => root.unmount()); container.remove(); localStorage.clear(); });
async function render(role: Role, mods = modules) {
  await act(async () => root.render(<MemoryRouter><ReportCommandCenter role={role} modules={mods} /></MemoryRouter>));
}
describe('report command center', () => {
  it('scopes layout preferences by tenant, user and role; rejects malformed saved widgets', () => {
    const ownerKey = preferenceKey(jwt('a','firm','owner'));
    expect(ownerKey).not.toEqual(preferenceKey(jwt('b','firm','owner')));
    expect(ownerKey).not.toEqual(preferenceKey(jwt('a','other','owner')));
    expect(ownerKey).not.toEqual(preferenceKey(jwt('a','firm','sales_rep')));
    expect(preferenceKey('invalid')).toBeNull();
    expect(cleanLayout(['sales', 'inventory', 'inventory', 'secret'], ['inventory'])).toEqual(['inventory']);
    expect(allowedWidgets('sales_rep', modules)).toEqual([]);
  });
  it('does not request shared financial or operational totals for a rep, including tampered preferences', async () => {
    const token = jwt('rep','firm','sales_rep'); localStorage.setItem('secretary_token', token);
    localStorage.setItem(preferenceKey(token)!, JSON.stringify(['sales','trend','finance','customers','inventory']));
    await render('sales_rep', []);
    expect(api.get).not.toHaveBeenCalled();
    expect(container.textContent).not.toContain('Net sales');
    expect(container.textContent).not.toContain('Total open AR');
  });
  it('renders net sales, trend and drilldowns only for authorized existing sales-report roles', async () => {
    const token = jwt('admin','firm','owner'); localStorage.setItem('secretary_token', token);
    localStorage.setItem(preferenceKey(token)!, JSON.stringify(['sales','breakdown']));
    const [start,end] = presetRange('mtd');
    vi.mocked(api.get).mockResolvedValue({ source:'connected_data', period:{start,end}, prior_period:{start:'2025-12-01',end:'2025-12-28'},
      facts:[[0,0,0,0,0,10000,1,0],[1,0,0,0,0,5000,1,0]],
      customers:[{id:'c',name:'Test account'}], products:[{id:'p',name:'Test product',sku:'',brand:'Test brand'}], reps:[''], quality:{lines_skipped:0},rep_field:'missing' });
    await render('owner');
    expect(container.textContent).toContain('$100');
    expect(container.textContent).toContain('Test brand');
    expect(container.querySelector('a[href*="brand=Test+brand"]')).not.toBeNull();
    expect(api.get).toHaveBeenCalledTimes(1);
    expect(container.textContent).not.toContain('Report library');
  });
  it('does not substitute zeros on a source outage', async () => {
    const token = jwt('admin','firm','owner'); localStorage.setItem('secretary_token', token);
    localStorage.setItem(preferenceKey(token)!, JSON.stringify(['sales']));
    vi.mocked(api.get).mockRejectedValue(new Error('unavailable'));
    await render('owner');
    expect(container.textContent).toContain('Source unavailable or incomplete');
    expect(container.textContent).not.toContain('$0');
  });
});
