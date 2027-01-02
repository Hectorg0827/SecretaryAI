import { pick } from '../components/ui/pickerTestHelper';
import { act, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { Simulate } from 'react-dom/test-utils';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../lib/api';
import { companySetup, readProducts } from '../lib/companySetup';
import { CollectionsPanel } from './CollectionsPanel';
import { CustomersTab } from './setup/CustomersTab';
import { EmailTab } from './setup/EmailTab';
import { PricesTab } from './setup/PricesTab';
import { StockTab } from './setup/StockTab';
import { Knowledge } from './Knowledge';

let root: Root | undefined;
let box: HTMLDivElement;
const flush = async () => { for (let i = 0; i < 6; i += 1) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };
const mount = async (node: ReactNode) => { box = document.createElement('div'); document.body.appendChild(box); root = createRoot(box); await act(async () => { root?.render(<MemoryRouter>{node}</MemoryRouter>); }); await flush(); };
const button = (text: string) => [...box.querySelectorAll('button')].find((b) => b.textContent?.startsWith(text)) as HTMLButtonElement;
const click = async (text: string) => { await act(async () => { button(text).click(); }); await flush(); };
const type = async (el: Element, value: string) => { await act(async () => { (el as HTMLInputElement).value = value; Simulate.change(el); }); };
const field = (label: string) => [...box.querySelectorAll('label')].find((l) => l.textContent?.startsWith(label))!.querySelector('input,select')!;
beforeEach(() => vi.restoreAllMocks());
afterEach(() => { act(() => root?.unmount()); box?.remove(); });

describe('Company Setup', () => {
  it('reads products pasted from Excel and names the lines it cannot use', () => {
    const { products, problems } = readProducts('Código\tNombre\tUnidad\nRUM\tRon Añejo\tcaja\nW1\tVino\nX\t\nrum\tRepeat\tcase\nY\tBarrel\tbarrel');
    expect(products).toEqual([{ sku: 'RUM', product_name: 'Ron Añejo', base_unit: 'case', qb_item_id: null }, { sku: 'W1', product_name: 'Vino', base_unit: 'case', qb_item_id: null }]);
    expect(problems.map((p) => p.slice(0, 6))).toEqual(['Line 4', 'Line 5', 'Line 6']);
  });

  it('shows QuickBooks products first and saves only after the person agrees', async () => {
    const wine = { sku: 'W', product_name: 'Wine', base_unit: 'case' as const, qb_item_id: '3' };
    vi.spyOn(companySetup, 'stock').mockResolvedValue({ warehouses: [], products: [] });
    vi.spyOn(companySetup, 'fromQuickBooks').mockResolvedValue({ products: [wine], left_out: 1, more: 0 });
    const save = vi.spyOn(companySetup, 'saveProducts').mockResolvedValue({ saved: 1 });
    await mount(<StockTab />);
    await click('Bring them from QuickBooks');
    expect(save).not.toHaveBeenCalled();
    expect(box.textContent).toContain('1 QuickBooks products were left out');
    await click('Add 1 products');
    expect(save).toHaveBeenCalledWith([wine]);
  });

  it('sets one kind for many customers and says how many were saved if it stops', async () => {
    vi.spyOn(companySetup, 'customers').mockResolvedValue({ customers: [{ id: '1', name: 'Bar Uno', state: 'NY' }, { id: '2', name: 'Bar Dos', state: 'NY' }] });
    vi.spyOn(companySetup, 'channels').mockResolvedValue({ channels: {} });
    const set = vi.spyOn(companySetup, 'setChannel').mockResolvedValueOnce({}).mockRejectedValueOnce(new Error('Try again'));
    await mount(<CustomersTab />);
    await click('Select all 2 shown');
    await type(box.querySelector('[aria-label="Set selected customers"]')!, 'on_premise'); await flush();
    expect(set).toHaveBeenCalledTimes(2);
    expect(box.querySelector('[role=alert]')?.textContent).toBe('1 of 2 were saved. Try again');
  });

  it('never overwrites a saved state from the Add form, and sends numbers as text', async () => {
    const ny = { state_code: 'NY', importer_margin_pct: 25 as unknown as string, state_excise_per_case: null, wholesaler_markup_pct: null, retailer_markup_pct: null, sales_tax_pct: null, source_note: 'x' };
    vi.spyOn(companySetup, 'rates').mockResolvedValue({ states: [ny], sku_profiles: [] });
    vi.spyOn(companySetup, 'specials').mockResolvedValue({ items: [], can_edit: true });
    vi.spyOn(companySetup, 'customers').mockResolvedValue({ customers: [] });
    const save = vi.spyOn(companySetup, 'saveState').mockResolvedValue({});
    await mount(<PricesTab />);
    const submit = async () => { await act(async () => { Simulate.submit(button('Save state').closest('form')!); }); await flush(); };
    await click('Add a state');
    await pick(field('State'), 'ny');
    await submit();
    expect(save).not.toHaveBeenCalled();
    await click('Cancel'); await click('Change'); await submit();
    expect(save).toHaveBeenCalledWith(expect.objectContaining({ state_code: 'NY', importer_margin_pct: '25', sales_tax_pct: null }));
  });

  it('sends only the case-size details the server accepts', async () => {
    const put = vi.spyOn(api, 'put').mockResolvedValue({});
    await companySetup.saveCaseSize({ sku: 'A/1', bottles_per_case: 12, bottle_size_ml: 750, annual_volume_cases: null, updated_at: 'x' } as never);
    expect(put).toHaveBeenCalledWith('/api/insights/landed-price-builder/sku-profiles/A%2F1', { bottles_per_case: 12, bottle_size_ml: 750, annual_volume_cases: null });
  });

  it('understands an address or a whole company in the email rules', async () => {
    vi.spyOn(companySetup, 'senderRules').mockResolvedValue({ rules: [] });
    const add = vi.spyOn(companySetup, 'addSenderRule').mockResolvedValue({});
    await mount(<EmailTab />);
    for (const who of ['@Bodega.com', 'Ana@bodega.com']) {
      await type(field('Email address'), who);
      await act(async () => { Simulate.submit(box.querySelector('form')!); }); await flush();
    }
    expect(add.mock.calls).toEqual([['domain', 'bodega.com', 'supplier_update'], ['address', 'ana@bodega.com', 'supplier_update']]);
  });
});

describe('Buttons that were missing', () => {
  it('writes payment reminders for the chosen customers and says nothing was sent', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ report_status: 'available_unreconciled', currency: 'USD', as_of: '2026-12-24', totals: { total_overdue: '10.00' }, reminder_drafts_enabled: true,
      priorities: [{ customer_id: 'c1', customer_name: 'Bar Uno', priority: 'high', collectible_overdue_amount: '10.00', disputed_amount: null, promise_status: null, recommended_action: 'call_customer' }] });
    const post = vi.spyOn(api, 'post').mockResolvedValue({ created: [{}], skipped: [] });
    await mount(<CollectionsPanel currency="" />);
    await act(async () => { box.querySelector<HTMLInputElement>('[aria-label="Remind Bar Uno"]')!.click(); });
    await click('Write reminders for 1');
    expect(post).toHaveBeenCalledWith('/api/finance/planning/ar/reminder-drafts', { language: 'en', customer_ids: ['c1'] });
    expect(box.textContent).toContain('Nothing was sent');
  });

  it('changes an existing company document instead of adding a copy', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (path: string) => (path.includes('/knowledge')
      ? { documents: [{ id: 'd1', title: 'Returns', body: 'Old', category: 'process', visible_roles: ['warehouse'] }], can_edit: true } : { templates: [] }) as never);
    const patch = vi.spyOn(api, 'patch').mockResolvedValue({}); const post = vi.spyOn(api, 'post');
    await mount(<Knowledge />);
    await click('Returns'); await click('Change');
    await type(box.querySelector('#kb-form textarea')!, 'New');
    await act(async () => { Simulate.submit(box.querySelector('#kb-form')!); }); await flush();
    expect(patch).toHaveBeenCalledWith('/api/workspace/knowledge/d1', { title: 'Returns', body: 'New', category: 'process', visible_roles: ['warehouse'] });
    expect(post).not.toHaveBeenCalled();
  });
});
