import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, type ComponentType } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import { api } from '../../../lib/api';
import BrandLifecycle, { meta as lifecycleMeta } from './brand-lifecycle';
import BrandStrategy, { meta as strategyMeta } from './brand-strategy';
import BrandCannibalization from './brand-cannibalization';
import PortfolioHealth from './portfolio-health';
import SupplierBrandReview from './supplier-brand-review';
import SupplierScorecards from './supplier-scorecards';
import BrandPromotions from './brand-promotions';
import BrandEvaluation, { meta as evaluationMeta } from './brand-evaluation';
import { INSIGHTS } from '../registry';

vi.mock('../../../lib/api', () => ({ api: { get: vi.fn(), post: vi.fn(), put: vi.fn() } }));
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const advisory = {
  status: 'analysis_only', source: 'connected_data', requires_human_review: true,
  actions_executed: false, generated_at: '2026-12-21T00:00:00Z',
};
const basis = {
  source_system: 'quickbooks', as_of: '2026-12-21T00:00:00Z', window: { start: '2025-12-21', end: '2026-12-21' },
  currency: 'QuickBooks home currency', unit_of_measure: 'cases', accounting_reconciled: false,
  brand_source_counts: { quickbooks: 3, product: 1 }, gaps: ['purchase_orders_unavailable'],
  rows_skipped: 2, lines_not_in_catalog: 0,
};

let root: Root | undefined;
let container: HTMLDivElement | undefined;

async function render(Page: ComponentType) {
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => { root?.render(<MemoryRouter><Page /></MemoryRouter>); });
  return container;
}

async function type(input: HTMLInputElement, value: string) {
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set;
  await act(async () => {
    setter?.call(input, value);
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
}

beforeEach(() => {
  vi.mocked(api.get).mockReset();
  vi.mocked(api.post).mockReset();
  vi.mocked(api.put).mockReset();
});

afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  root = undefined;
  container?.remove();
  container = undefined;
});

describe('brand and portfolio insight pages', () => {
  it('register for owners and managers only', () => {
    const slugs = ['brand-lifecycle', 'brand-strategy', 'brand-cannibalization', 'portfolio-health',
      'supplier-brand-review', 'supplier-scorecards', 'brand-promotions', 'brand-evaluation'];
    for (const slug of slugs) {
      const mod = INSIGHTS.find((m) => m.meta.slug === slug);
      expect(mod, slug).toBeDefined();
      expect([...(mod?.meta.roles ?? [])].sort()).toEqual(['manager', 'owner']);
    }
    expect(lifecycleMeta.group).toBe('Growth');
    expect(strategyMeta.slug).toBe('brand-strategy');
    expect(evaluationMeta.slug).toBe('brand-evaluation');
  });

  it('shows lifecycle stages, actions and the data source', async () => {
    vi.mocked(api.get).mockResolvedValue({
      ...advisory, months: [], stage_counts: { launch: 1, decline: 1 }, basis,
      brands: [
        { brand: 'Valley', stage: 'decline', explanation: 'Last 3 months -50.0%', recommended_actions: ['Find out why'],
          monthly_cases: [], change_3m_pct: -50, net_sales: 1200, suppliers: ['Bodega Sur'] },
        { brand: 'Coast', stage: 'launch', explanation: 'First sale 1 month ago', recommended_actions: ['Track reorders'],
          monthly_cases: [], change_3m_pct: null, net_sales: 720, suppliers: [] },
      ],
    });
    const page = await render(BrandLifecycle);
    expect(api.get).toHaveBeenCalledWith('/api/insights/brand-lifecycle?months=12');
    const text = page.textContent ?? '';
    expect(text).toContain('Declining');
    expect(text).toContain('Find out why');
    expect(text).toContain('Bodega Sur');
    expect(text).toContain('Source: QuickBooks');
    expect(text).toContain('suppliers are unknown');
    expect(text).toContain('2 record(s) could not be read');
  });

  it('shows strategy rankings and explains missing channels', async () => {
    const row = { name: 'Coast', action: 'grow', why: 'margin 60.0%', net_sales: 720, growth_pct: null,
      margin_pct: 60, share_pct: 30, coverage_pct: 60 };
    vi.mocked(api.get).mockResolvedValue({ ...advisory, period: { start: '', end: '' }, basis,
      brands: [row], states: [{ ...row, name: 'CA', action: 'review_drop' }], channels: [], channels_set_up: false });
    const text = (await render(BrandStrategy)).textContent ?? '';
    expect(text).toContain('Grow');
    expect(text).toContain('Review: drop?');
    expect(text).toContain('Sales channels (on-premise, off-premise, chains) are not in QuickBooks');
  });

  it('shows cannibalization pairs', async () => {
    vi.mocked(api.get).mockResolvedValue({ ...advisory, period: {}, previous_period: {}, likely_pairs: 1, basis,
      pairs: [{ gaining_brand: 'Coast', losing_brand: 'Valley Blanc', shared_accounts: 3, substituted_cases: 24,
        losing_change_in_shared_accounts_pct: -80, losing_change_in_other_accounts_pct: 0,
        likely_cannibalization: true, explanation: 'x' }] });
    const text = (await render(BrandCannibalization)).textContent ?? '';
    expect(text).toContain('1 likely case(s) found.');
    expect(text).toContain('Valley Blanc');
    expect(text).toContain('-80.0%');
  });

  it('shows portfolio health and supplier dependence', async () => {
    const conc = { total: 100, top_share_pct: 75, hhi: 6250, level: 'high',
      shares: [{ name: 'Bodega Sur', amount: 75, share_pct: 75 }] };
    vi.mocked(api.get).mockResolvedValue({ ...advisory, basis,
      counts: { active: 3, slow: 0, dead: 1, dormant_no_stock: 0, not_determined: 0 },
      dead_stock_value_at_cost: 600,
      skus: [{ item_id: '4', name: 'Old Port', group: 'Porto', status: 'dead', days_since_last_sale: null,
        stock: 40, stock_value_at_cost: 600 }],
      range_gaps: { groups: [{ group: 'Coast', active_skus: 1, missing_price_bands: ['value'], gaps: ['single_active_sku'] }] },
      supplier_concentration_by_sales: conc, supplier_concentration_by_purchases: { ...conc, level: 'low' } });
    const text = (await render(PortfolioHealth)).textContent ?? '';
    expect(text).toContain('Dead stock');
    expect(text).toContain('$600.00 at cost');
    expect(text).toContain('High dependence');
    expect(text).toContain('Largest: Bodega Sur at 75.0%');
    expect(text).toContain('Coast: only one selling product; nothing at value price');
  });

  it('shows the supplier review and downloads the pack', async () => {
    vi.mocked(api.get).mockResolvedValue({ ...advisory, quarter: '2026 Q3', quarter_complete: true, supplier: null,
      markdown: '# Quarterly brand review', csv: 'quarter,brand\n', basis,
      brands: [{ brand: 'Valley', suppliers: ['Bodega Sur'], depletions_cases: 120, previous_depletions_cases: 100,
        depletion_change_pct: 20, distribution_points: 5, previous_distribution_points: 4,
        accounts_gained: ['A'], accounts_lost: [], territories: [{ state: 'CA', cases: 100, buying_accounts: 4,
          active_accounts: 5, coverage_pct: 80 }] }] });
    const createUrl = vi.fn(() => 'blob:x');
    const revoke = vi.fn();
    Object.assign(URL, { createObjectURL: createUrl, revokeObjectURL: revoke });
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    const page = await render(SupplierBrandReview);
    expect(vi.mocked(api.get).mock.calls[0][0]).toMatch(/^\/api\/insights\/supplier-brand-review\?year=\d{4}&quarter=[1-4]$/);
    expect(page.textContent).toContain('CA: 100 cs, 80.0% of accounts');
    const button = [...page.querySelectorAll('button')].find((b) => b.textContent === 'Download report');
    await act(async () => { button?.click(); });
    expect(createUrl).toHaveBeenCalled();
    expect(click).toHaveBeenCalled();
    click.mockRestore();
  });

  it('shows supplier scorecards and saves a promised lead time', async () => {
    vi.mocked(api.get).mockResolvedValue({ ...advisory, basis: { ...basis, not_scored: ['responsiveness'] },
      suppliers: [{ supplier: 'Bodega Sur', purchase_orders: 2, promised_lead_days: null, on_time_pct: null,
        fill_rate_pct: 90, damage_rate_pct: 1.1, composite_score: null, median_lead_days: 45,
        lead_time_spread_days: 30, price_changes: [{ item: 'Valley Red', first_date: '', first_cost: 9.5,
          latest_date: '', latest_cost: 10, change_pct: 5.3 }], price_increases: 1, brands: ['Valley'], gaps: [] }] });
    vi.mocked(api.put).mockResolvedValue({});
    const page = await render(SupplierScorecards);
    expect(page.textContent).toContain('Not enough data');
    expect(page.textContent).toContain('Valley Red: +5.3%');
    await type(page.querySelector('input[aria-label="Promised days for Bodega Sur"]') as HTMLInputElement, '45');
    const save = [...page.querySelectorAll('button')].find((b) => b.textContent === 'Save');
    await act(async () => { save?.click(); });
    expect(api.put).toHaveBeenCalledWith('/api/insights/supplier-scorecards/profiles',
      { supplier_ref: 'Bodega Sur', promised_lead_days: 45 });
  });

  it('records a promotion and shows measured results', async () => {
    vi.mocked(api.get).mockResolvedValue({ ...advisory, basis, promotions: [{ id: 'p1', name: 'Spring DA', brand: 'Valley',
      kind: 'depletion_allowance', start_date: '2026-03-01', end_date: '2026-03-31', baseline_cases: 100,
      promo_cases: 150, lift_pct: 50, post_period_change_pct: -10, incremental_gross_profit: 250,
      distributor_cost: 200, net_return: 50, roi_pct: 25, verdict: 'worked', supplier_funded: false, gaps: [] }] });
    vi.mocked(api.post).mockResolvedValue({ id: 'p2', saved: true });
    const page = await render(BrandPromotions);
    expect(page.textContent).toContain('Paid off');
    expect(page.textContent).toContain('100 → 150');
    await type(page.querySelector('input[aria-label="Name"]') as HTMLInputElement, 'Fall DA');
    await type(page.querySelector('input[aria-label="Brand"]') as HTMLInputElement, 'Coast');
    await type(page.querySelector('input[aria-label="Starts"]') as HTMLInputElement, '2026-10-01');
    await type(page.querySelector('input[aria-label="Ends"]') as HTMLInputElement, '2026-10-31');
    await type(page.querySelector('input[aria-label="Allowance per case"]') as HTMLInputElement, '1.5');
    await act(async () => { page.querySelector('form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })); });
    expect(api.post).toHaveBeenCalledWith('/api/insights/brand-promotions', expect.objectContaining({
      name: 'Fall DA', brand: 'Coast', kind: 'depletion_allowance', allowance_per_case: 1.5, fixed_cost: 0 }));
    expect(page.textContent).toContain('Promotion saved.');
  });

  it('scores a candidate brand with explained factors', async () => {
    vi.mocked(api.post).mockResolvedValue({ ...advisory, source: 'user_supplied', candidate: 'Reserva',
      decision: 'develop', decision_reason: 'Develop: promising, but label or state registration must be finished first.',
      total_score: 72.5, saved: false, supplier_history: 'New supplier', basis,
      factors: { margin: { score: 90, why: 'Margin 52.0% vs your current median', weight: 0.25 } } });
    const page = await render(BrandEvaluation);
    await type(page.querySelector('input[aria-label="Brand name"]') as HTMLInputElement, 'Reserva');
    await type(page.querySelector('input[aria-label="Group"]') as HTMLInputElement, 'Tequila');
    await type(page.querySelector('input[aria-label="Landed cost per case"]') as HTMLInputElement, '12');
    await type(page.querySelector('input[aria-label="Selling price per case"]') as HTMLInputElement, '25');
    await act(async () => { page.querySelector('form')?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })); });
    expect(api.post).toHaveBeenCalledWith('/api/insights/brand-evaluation/evaluate', expect.objectContaining({
      candidate_name: 'Reserva', group: 'Tequila', landed_cost_per_case: 12, planned_price_per_case: 25, save: false }));
    const text = page.textContent ?? '';
    expect(text).toContain('Develop first');
    expect(text).toContain('72.5/100');
    expect(text).toContain('Margin 52.0%');
  });

  it('shows an error instead of empty data when the source fails', async () => {
    vi.mocked(api.get).mockRejectedValue(new Error('Sales history is unavailable; no analysis was produced'));
    const page = await render(PortfolioHealth);
    expect(page.querySelector('[role="alert"]')?.textContent).toContain('Sales history is unavailable');
    expect(page.querySelector('table')).toBeNull();
  });
});
