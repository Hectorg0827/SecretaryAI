import { act, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { Simulate } from 'react-dom/test-utils';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../lib/api';
import { pricingDesk, rateChanges, showRate, type ImportPreview, type Product, type Proposal, type RateChange } from '../lib/pricingDesk';
import { ApprovalsTab } from './pricing/ApprovalsTab';
import { ImportPanel } from './pricing/ImportPanel';
import { ProductForm } from './pricing/ProductForm';
import { ProductsTab } from './pricing/ProductsTab';
import { RatesTab } from './pricing/RatesTab';
import { RateChanges } from './RateChanges';

let root: Root | undefined;
let box: HTMLDivElement;
const flush = async () => { for (let i = 0; i < 5; i += 1) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };
const mount = async (node: ReactNode) => {
  box = document.createElement('div'); document.body.appendChild(box); root = createRoot(box);
  await act(async () => { root?.render(<MemoryRouter>{node}</MemoryRouter>); });
  await flush();
};
const button = (text: string) => [...box.querySelectorAll('button')].find((b) => b.textContent?.startsWith(text)) as HTMLButtonElement;
const click = async (text: string) => { await act(async () => { button(text).click(); }); await flush(); };
const field = (label: string) => [...box.querySelectorAll('label')].find((l) => l.textContent?.startsWith(label))!.querySelector('input,select') as HTMLInputElement;
const type = async (el: HTMLInputElement, value: string) => { await act(async () => { el.value = value; Simulate.change(el); }); };
const check = async (el: HTMLInputElement) => { await act(async () => { el.click(); }); };

beforeEach(() => vi.restoreAllMocks());
afterEach(() => { act(() => root?.unmount()); box?.remove(); });

const product: Product = {
  sku: 'RUM', name: 'Ron Viejo', tax_class: 'spirits', abv_pct: '40', bottle_ml: '750', bottles_per_case: 12, origin_country: 'DO', trade_agreement: false,
  fob_per_case: '60', missing: [], price: '150', price_approved: true, has_approved_price: true, qb_item_id: '1', qb_sync_state: 'in_sync', qb_sync_note: '', margin_pct: '24.8',
  cost: { complete: true, missing_details: [], rates_needed: [], notes: [], total_per_case: '112.7603',
    lines: [{ component: 'fob', label: 'FOB price', amount: '60.0000', how: 'You entered this', source_url: null }, { component: 'mpf', label: 'Customs processing fee', amount: '0.2078', how: '0.3464% of FOB', source_url: 'https://cbp.gov/x' }] },
};
const preview: ImportPreview = {
  rows: [
    { sku: 'M1', name: 'Malbec', status: 'new', changes: [], guessed: { fob_per_case: 'cost column' }, missing: [], tax_class: 'still_wine', fob_per_case: '38.5' },
    { sku: 'M2', name: 'Same', status: 'same', changes: [], guessed: {}, missing: [] },
  ],
  skipped: [], columns: { sku: 'Código', unit_cost: 'Costo' }, summary: { new: 1, changed: 0, same: 1, skipped: 0, ready: 1, incomplete: 1 },
};
const proposal: Proposal = {
  id: 'p1', sku: 'RUM', name: 'Ron Viejo', package_label: '12×750ml', market_code: 'NY', channel: 'retail', current_price: '150.00', proposed_price: '153.99', approved_price: null,
  current_cost: '112.76', new_cost: '115.76', options: { hold_price: { price: '150.00', margin_pct: '22.8' }, keep_margin: { price: '153.99', margin_pct: '24.8' } },
  effective_from: '2027-03-01', posting_due_on: '2027-02-05', reason: 'Tariff', status: 'proposed', posting_state: 'to_post', posted_price: null, posted_reference: '', mine: false, rate_confirmed: true,
};

describe('Pricing Desk', () => {
  it('shows the full cost built from the FOB price', async () => {
    vi.spyOn(pricingDesk, 'products').mockResolvedValue({ products: [product], state: 'NY', rates_needed: [], can_edit: true, sees_costs: true });
    await mount(<ProductsTab settings={null} onRates={() => {}} />);
    expect(box.textContent).toContain('$112.76');
    await click('Cost');
    expect(box.textContent).toContain('$60.00');
    expect(box.textContent).toContain('$0.2078');
    expect(box.querySelector('a')?.getAttribute('href')).toBe('https://cbp.gov/x');
  });

  it('hides costs and editing from people who may not see them', async () => {
    vi.spyOn(pricingDesk, 'products').mockResolvedValue({ products: [{ ...product, cost: undefined }], state: 'NY', rates_needed: [], can_edit: false, sees_costs: false });
    await mount(<ProductsTab settings={null} onRates={() => {}} />);
    expect(box.textContent).not.toContain('FOB');
    expect(button('Add a product')).toBeUndefined();
  });

  it('leaves a guessed FOB blank until the person says the cost column is FOB', async () => {
    vi.spyOn(pricingDesk, 'importText').mockResolvedValue(preview);
    const save = vi.spyOn(pricingDesk, 'importSave').mockResolvedValue({ saved: 1, kept_approved_price: [] });
    await mount(<ImportPanel onDone={() => {}} onCancel={() => {}} />);
    const area = box.querySelector('textarea')!;
    await act(async () => { area.value = 'x'; Simulate.change(area); });
    await click('Read these cells');
    expect(save).not.toHaveBeenCalled();
    await click('Save 1 products');
    expect(save).toHaveBeenCalledWith([{ sku: 'M1', name: 'Malbec', tax_class: 'still_wine' }]);
    save.mockClear();
    await click('Back'); await click('Read these cells');
    await check([...box.querySelectorAll('label')].find((l) => l.textContent?.includes('cost column'))!.querySelector('input')!);
    await click('Save 1 products');
    expect(save).toHaveBeenCalledWith([{ sku: 'M1', name: 'Malbec', tax_class: 'still_wine', fob_per_case: '38.5' }]);
  });

  it('sends only the changed details when one product is edited', async () => {
    const save = vi.spyOn(pricingDesk, 'saveProduct').mockResolvedValue({ missing: [] });
    await mount(<ProductForm product={product} countries={[{ code: 'DO', name: 'Dominican Republic' }]} onDone={() => {}} onCancel={() => {}} />);
    await type(field('FOB price per case'), '62.50');
    await act(async () => { Simulate.submit(box.querySelector('form')!); });
    expect(save).toHaveBeenCalledWith({ sku: 'RUM', fob_per_case: '62.50' });
  });

  it('confirms rates only after the person says they checked the links', async () => {
    vi.spyOn(pricingDesk, 'products').mockResolvedValue({ products: [product], state: 'NY', rates_needed: [{ rule_key: 'mpf', jurisdiction: 'US', category: 'spirits', what: '', reason: '', products: 1 }], can_edit: true, sees_costs: true });
    vi.spyOn(pricingDesk, 'rates').mockResolvedValue({ read_on: '2026-12-24', can_confirm: true, rates: [
      { key: 'a', rule_key: 'mpf', title: 'Customs fee', jurisdiction: 'US', category: 'all', suggested_value: '0.3464', unit: 'percent_of_value', source_url: 'https://cbp.gov', note: '', state: 'needs_confirmation', confirmed_value: null, last_checked: null },
      { key: 'b', rule_key: 'other', title: 'Not needed', jurisdiction: 'US-FL', category: 'all', suggested_value: '1', unit: 'percent_of_value', source_url: 'https://x.gov', note: '', state: 'needs_confirmation', confirmed_value: null, last_checked: null }] });
    const confirm = vi.spyOn(pricingDesk, 'confirmRates').mockResolvedValue({ confirmed: 1 });
    await mount(<RatesTab />);
    expect(box.textContent).not.toContain('Not needed');
    await click('Select all shown');
    expect(button('Confirm 1').disabled).toBe(true);
    await check([...box.querySelectorAll('label')].find((l) => l.textContent?.includes('I checked'))!.querySelector('input')!);
    await click('Confirm 1');
    expect(confirm).toHaveBeenCalledWith(['a']);
  });

  it.each([[{ mine: true }, 'someone else'], [{ rate_confirmed: false }, 'confirm the new rate']])('blocks approval when %o', async (over, why) => {
    vi.spyOn(pricingDesk, 'proposals').mockResolvedValue({ proposals: [{ ...proposal, ...over }], can_approve: true, can_post: true });
    await mount(<ApprovalsTab />);
    expect(button('Approve').disabled).toBe(true);
    expect(box.textContent).toContain(why);
  });

  it('approves the option the person picked', async () => {
    vi.spyOn(pricingDesk, 'proposals').mockResolvedValue({ proposals: [proposal], can_approve: true, can_post: true });
    const approve = vi.spyOn(pricingDesk, 'approve').mockResolvedValue({});
    await mount(<ApprovalsTab />);
    await click('Keep the price'); await click('Approve');
    expect(approve).toHaveBeenCalledWith('p1', '150.00');
  });

  it('says so when the posted price is not the approved one', async () => {
    vi.spyOn(pricingDesk, 'proposals').mockResolvedValue({ proposals: [{ ...proposal, status: 'approved', approved_price: '153.99' }], can_approve: false, can_post: true });
    vi.spyOn(pricingDesk, 'posted').mockResolvedValue({ matches: false });
    await mount(<ApprovalsTab />);
    await type(field('Price you posted'), '150.00'); await type(field('Confirmation'), 'SLA-1');
    await click('Record posting');
    expect(box.querySelector('[role=alert]')?.textContent).toContain('different from the approved $153.99');
  });
});

describe('Rate Changes', () => {
  const change: RateChange = {
    id: 'c1', title: 'Tariff on Dominican goods', old_value: '12.5', new_value: '17.5', value_unit: 'percent_of_value', effective_on: '2027-02-02', source_url: 'https://ustr.gov/x', evidence: '',
    found_by: 'person', status: 'needs_confirmation', prices: { proposed: 2, approved: 0, to_post: 0, posted: 0 },
    steps: [{ department: 'compliance', step_key: 'check', instruction: 'Check the link', due_on: '2026-12-26', status: 'open', overdue: true, can_finish: true, note: '' }],
  };
  it('follows every department and lets leadership confirm', async () => {
    vi.spyOn(rateChanges, 'list').mockResolvedValue({ changes: [change], can_confirm: true, can_report: true });
    vi.spyOn(rateChanges, 'reviews').mockResolvedValue({ reviews: [], can_run: true });
    const confirm = vi.spyOn(rateChanges, 'confirm').mockResolvedValue({ proposed: 2 });
    const step = vi.spyOn(rateChanges, 'stepDone').mockResolvedValue({});
    await mount(<RateChanges />);
    expect(box.textContent).toContain('12.5% → 17.5%');
    expect(box.textContent).toContain('Late, was due 2026-12-26');
    await click('Mark done');
    expect(step).toHaveBeenCalledWith('c1', 'compliance', 'check', '');
    expect(button('Confirm this rate').disabled).toBe(true);
    await check([...box.querySelectorAll('label')].find((l) => l.textContent?.includes('I checked'))!.querySelector('input')!);
    await click('Confirm this rate');
    expect(confirm).toHaveBeenCalledWith('c1', { effective_on: '2027-02-02' });
  });
  it('writes rates in plain words', () => {
    expect(showRate('12.5000', 'percent_of_value')).toBe('12.5%');
    expect(showRate('10', 'percent_of_value')).toBe('10%');
    expect(showRate('1.070', 'USD_per_wine_gallon')).toBe('$1.07 per gallon');
  });
});


it('shows a blocked trade practice rather than approval', async () => {
  vi.spyOn(pricingDesk, 'proposals').mockResolvedValue({proposals: [], can_approve: true, can_post: true});
  const checkTrade = vi.spyOn(api, 'post').mockResolvedValue({overall:'blocked_by_verified_rule',
    findings:[{jurisdiction_code:'US-NY',explanation:'Verified rule prohibits this.'}]});
  await mount(<ApprovalsTab />);
  await type(field('Proposed value'), '25');
  await click('Check practice');
  expect(checkTrade).toHaveBeenCalledWith('/api/pricing-desk/trade-review', {state:'NY',category:'spirits',kind:'discount',value_usd:'25'});
  expect(box.textContent).toContain('blocked by verified rule');
  expect(box.textContent).toContain('Human review of the complete transaction');
});
