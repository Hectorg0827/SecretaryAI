import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({ marketOptions: vi.fn(), marketApplications: vi.fn(), marketCatalog: vi.fn(),
  coverage: vi.fn(), attention: vi.fn(), marketHistory: vi.fn(), marketCreate: vi.fn(), marketStatus: vi.fn() }));
vi.mock('../../lib/complianceDepartmentApi', () => ({ complianceDepartmentApi: mocks }));
vi.mock('../../hooks/useAuth', () => ({ useAuth: () => ({ role: 'compliance' }) }));
import { MarketAccessPanel } from './MarketAccessPanel';

let root: Root;
let el: HTMLDivElement;
const record = { id: 'fixture', home_state: 'NY', destination_state: 'MA', program: 'nonresident_vendor',
  category: 'wine', activity: 'Supply wholesalers', status: 'ready_for_review', source_url: 'https://example.gov',
  renewal: null, clearance: 'not_determined' };
async function mount() {
  el = document.createElement('div'); document.body.appendChild(el); root = createRoot(el);
  await act(async () => { root.render(<MarketAccessPanel onProducts={vi.fn()} onCheck={vi.fn()} />); });
  await act(async () => { await Promise.resolve(); });
}
beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  vi.clearAllMocks();
  mocks.marketOptions.mockResolvedValue({states:['NY','MA'],programs:['nonresident_vendor'],categories:['wine','spirits'],research_sources:{},checklist:{}});
  mocks.marketApplications.mockResolvedValue({ applications: [record] });
  mocks.marketCatalog.mockResolvedValue({ count: 81, matched: 0, products: [] });
  mocks.marketHistory.mockResolvedValue({events:[]});
  mocks.coverage.mockResolvedValue({topics:[{topic:'brand_registration.required',status:'missing'}],notice:'Not clearance'});
  mocks.attention.mockResolvedValue({items:[{key:'r',title:'Active recall requires attention',detail:'Review quarantine',urgent:true}]});
});
afterEach(async () => { await act(async () => root.unmount()); el.remove(); });
describe('Market access', () => {
  it('states scope and exposes registry gaps without calling them legal clearance', async () => {
    await mount();
    expect(el.textContent).toContain('0 / 81');
    expect(el.textContent).toContain('not authorization to sell or ship');
    const card = [...el.querySelectorAll('button')].find(b => b.textContent?.includes('Awaiting review'))!;
    await act(async () => card.click());
    expect(el.textContent).toContain('Reviewed agency guidance');
    expect([...el.querySelectorAll('option')].map(o => o.value)).not.toContain('signed_off');
  });
  it('shows missing scoped evidence and actionable current attention', async () => {
    await mount();
    const button = [...el.querySelectorAll('button')].find(b => b.textContent === 'Review evidence')!;
    await act(async () => button.click());
    expect(el.textContent).toContain('Missing evidence');
    expect(el.textContent).toContain('Active recall requires attention');
  });
  it('shows data unavailable rather than zero for source outage', async () => {
    mocks.marketApplications.mockRejectedValue(new Error('Synthetic outage'));
    mocks.marketCatalog.mockRejectedValue(new Error('QuickBooks unavailable'));
    await mount();
    expect(el.textContent).toContain('Application data unavailable');
    expect(el.textContent).toContain('QuickBooks unavailable');
    expect(el.textContent).not.toContain('0 / 81');
  });
});
