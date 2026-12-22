import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, type ComponentType } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import { api } from '../../../lib/api';
import PricingIntegrity, { dollars, meta as integrityMeta, type PricingIntegrityResponse } from './pricing-integrity';
import PricingHealth, { type PricingHealthResponse } from './pricing-health';
import CostCreep, { inCurrency, type CostCreepResponse } from './cost-creep';
import LandedPriceBuilder, { type LadderResponse, type LandedResponse } from './landed-price-builder';

let root: Root | undefined;
let container: HTMLDivElement | undefined;

async function render(Page: ComponentType) {
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => { root?.render(<MemoryRouter><Page /></MemoryRouter>); });
  await act(async () => {});
  return container;
}

afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  root = undefined;
  container?.remove();
  container = undefined;
  vi.restoreAllMocks();
});

const STAMP = {
  status: 'analysis_only', source: 'connected_data', requires_human_review: true,
  actions_executed: false, generated_at: '2026-12-22T00:00:00Z',
} as const;

const INTEGRITY: PricingIntegrityResponse = {
  ...STAMP, days: 90, lines_checked: 3, lines_assessed: 2, not_assessed_reasons: { pack_size_needed: 1 },
  settings_missing: [], giveaway_needing_action: '1250.50',
  giveaway_by_class: { under_price: '1000.00', expired_deal_still_used: '250.50', stale_open_deal: '0.00', authorized_special: '40.00' },
  by_account: [{ name: 'Bodega Uno (c1)', giveaway: '1250.50', lines: 2 }],
  by_rep: [{ name: 'Ana', giveaway: '1250.50', lines: 2 }],
  by_brand: [{ name: 'Isla', giveaway: '1250.50', lines: 2 }],
  flagged_lines: [{ invoice_id: '1001', invoice_date: '2026-12-01', customer_name: 'Bodega Uno', sales_rep: 'Ana',
    sku: 'RUM-750', classification: 'expired_deal_still_used', reason: '', cases: '10',
    charged_per_case: '90.00', reference_per_case: '115.05', giveaway: '250.50' }],
  deal_reviews: [{ record_id: 'd1', customer_name: 'Bodega Uno', customer_ref: 'c1', sku: 'RUM-750',
    special_price_per_case: '90.00', starts_on: '2025-01-01', ends_on: null,
    issue: 'open_ended_deal_older_than_limit', age_days: 700 }],
  coverage_complete: false,
};

describe('pricing workstream insights', () => {
  it('formats exact decimal strings without floating point', () => {
    expect(dollars('1234567.5')).toBe('$1,234,567.50');
    expect(dollars('-3.4')).toBe('-$3.40');
    expect(dollars(null)).toBe('—');
    expect([...integrityMeta.roles].sort()).toEqual(['manager', 'owner', 'pricing_billbacks']);
  });

  it('shows given-away dollars by rep, account and brand, and deals to review', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue(INTEGRITY);
    const page = await render(PricingIntegrity);
    expect(get).toHaveBeenCalledWith('/api/insights/pricing-integrity?days=90');
    const text = page.textContent ?? '';
    expect(text).toContain('$1,250.50');
    expect(text).toContain('Expired deal still used');
    expect(text).toContain('No end date and older than your limit');
    expect(text).toContain('1 × pack size needed');
    expect(page.querySelectorAll('section[aria-label="Lines to fix"] tbody tr')).toHaveLength(1);
  });

  it('asks for settings instead of showing numbers when they are missing', async () => {
    vi.spyOn(api, 'get').mockResolvedValue({ ...INTEGRITY, settings_missing: ['invoice_quantity_unit'] });
    const put = vi.spyOn(api, 'put').mockResolvedValue({ saved: true });
    const page = await render(PricingIntegrity);
    expect(page.textContent).not.toContain('$1,250.50');
    await act(async () => {
      page.querySelector('form[aria-label="Pricing settings"]')
        ?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    });
    expect(put).toHaveBeenCalledWith('/api/insights/pricing-integrity/settings',
      { invoice_quantity_unit: 'case', invoice_currency: 'USD' });
  });

  it('shows an error, never an empty report, when sources are down', async () => {
    vi.spyOn(api, 'get').mockRejectedValue(new Error('Pricing sources unavailable; no pricing check was produced'));
    const page = await render(PricingIntegrity);
    expect(page.querySelector('[role="alert"]')?.textContent).toContain('Pricing sources unavailable');
  });

  it('renders the monthly health report with trend and top fixes', async () => {
    const report: PricingHealthResponse = {
      ...STAMP, report_month: '2026-11', giveaway_needing_action: '220.00', direction: 'worse',
      change_vs_previous_month_pct: '340.0',
      trend: [{ month: '2026-10', giveaway_needing_action: '50.00' }, { month: '2026-11', giveaway_needing_action: '220.00' }],
      by_rep: [{ name: 'Ana', giveaway: '200.00', lines: 2 }], by_account: [], by_brand: [],
      top_fixes: [{ action: 'Bill Bodega Uno the price-book price for RUM', giveaway: '200.00', lines: 2, sales_reps: ['Ana'] }],
      settings_missing: [], coverage_complete: true,
    };
    vi.spyOn(api, 'get').mockResolvedValue(report);
    const text = (await render(PricingHealth)).textContent ?? '';
    expect(text).toContain('Worse than the month before (340.0%)');
    expect(text).toContain('Bill Bodega Uno the price-book price for RUM — $200.00');
    expect(text).toContain('Each fix needs a person to approve it');
  });

  it('renders cost creep alerts and missing volume honestly', async () => {
    const creep: CostCreepResponse = {
      ...STAMP, window_shipments: 3,
      alerts: [{ severity: 'alert', title: 'Freight cost creeping up for RUM',
        message: 'Freight per case rose 8.0% over the last 3 shipments ($2.50 to $2.70); about $800.00 a year.',
        yearly_impact: '800.00', includes_unverified_costs: true }],
      trends: [{ source: 'pricing_cost_lines', scope: 'RUM', component: 'freight', component_label: 'Freight',
        status: 'creeping_up', change_pct: '8.0', yearly_impact: '800.00', annual_volume_basis: 'company_supplied',
        shipments: [{ shipment_ref: 'S1', as_of: '2026-01-01', per_case: '2.5000' }, { shipment_ref: 'S3', as_of: '2026-03-01', per_case: '2.7000' }] },
      { source: 'logistics_ledger', scope: 'ALL', component: 'duty', component_label: 'Duty', status: 'stable',
        annual_volume_basis: 'unknown', shipments: [] }],
    };
    vi.spyOn(api, 'get').mockResolvedValue(creep);
    const text = (await render(CostCreep)).textContent ?? '';
    expect(text).toContain('Freight per case rose 8.0%');
    expect(text).toContain('Includes costs not yet verified.');
    expect(text).toContain('$2.50 → $2.70');
    expect(text).toContain('Volume needed');
  });

  it('keeps each cost trend in its own currency', () => {
    expect(inCurrency('2.5000', 'EUR')).toBe('EUR 2.50');
    expect(inCurrency('2.5', 'USD')).toBe('$2.50');
    expect(inCurrency('2.5')).toBe('$2.50');
  });

  it('builds a state ladder and shows rate needed instead of inventing tax', async () => {
    const landed: LandedResponse = { ...STAMP, items: [{ sku: 'RUM', cost_as_of: '2026-06-01', fob_per_case: '60.0000',
      landed_per_case: '70.0000', landed_per_bottle: null, bottles_per_case: null, status: 'estimated',
      missing_components: ['insurance'] }] };
    const ladder: LadderResponse = { ...STAMP, sku: 'RUM', state_code: 'FL', inputs_missing: ['sales_tax_pct'], complete: false,
      steps: [
        { step: 'landed', status: 'calculated', missing_inputs: [], per_case: '70.00', per_bottle: null, formula: '' },
        { step: 'retail_shelf_price_with_tax', status: 'rate_needed', missing_inputs: ['sales_tax_pct'], per_case: null, per_bottle: null, formula: '' },
      ] };
    const get = vi.spyOn(api, 'get').mockImplementation(async (path: string) => (path.includes('ladder') ? ladder : landed));
    const page = await render(LandedPriceBuilder);
    expect(page.textContent).toContain('Bottles per case needed');
    expect(page.textContent).toContain('Estimated (missing insurance)');
    const set = (name: string, value: string) => {
      const field = page.querySelector(`input[name="${name}"]`) as HTMLInputElement;
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')?.set?.call(field, value);
      field.dispatchEvent(new Event('input', { bubbles: true }));
    };
    await act(async () => { set('sku', 'RUM'); set('state', 'FL'); });
    await act(async () => {
      page.querySelector('form[aria-label="State price builder"]')
        ?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    });
    expect(get).toHaveBeenCalledWith('/api/insights/landed-price-builder/ladder?sku=RUM&state=FL');
    expect(page.textContent).toContain('Rate needed (sales tax pct)');
    expect(page.textContent).toContain('Lion BI does not supply legal tax rates');
  });
});
