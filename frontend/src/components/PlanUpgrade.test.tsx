import React from 'react';
import { afterEach, describe, expect, it } from 'vitest';
import { PlanGate, formatCents, monthlyPriceText } from './PlanUpgrade';
import { BillingStatus } from './BillingStatus';
import { cleanup, mockApi, render, setRole } from './logistics/logisticsTestHarness';
import type { Role } from '../hooks/useAuth';

const ENTITLEMENTS = '/api/billing/entitlements';
const SUBSCRIPTION = '/api/billing/subscription';
const PLANS = '/api/billing/plans';

const PRO = {
  id: 'professional', name: 'Professional', audience: 'Importers with $3M-$10M annual revenue',
  price_monthly_cents: 59900, price_monthly_max_cents: null, price_yearly_cents: 599000,
  entitlements: ['dashboard', 'logistics_pipeline'], entitlement_labels: ['Dashboard', 'Full logistics pipeline'],
};
const ENT = {
  id: 'enterprise', name: 'Enterprise', price_monthly_cents: 99900, price_monthly_max_cents: 149900,
  price_yearly_cents: 999000,
  entitlements: ['dashboard', 'logistics_pipeline', 'api_access'],
  entitlement_labels: ['Dashboard', 'Full logistics pipeline', 'API access'],
};
const STARTER_READ = {
  billing_enabled: true, plan_id: 'starter',
  plan: { id: 'starter', name: 'Starter', price_monthly_cents: 29900, entitlements: ['dashboard'], entitlement_labels: ['Dashboard'] },
  entitlements: ['dashboard'], upgrades: [PRO, ENT],
};

async function gate(role: Role, read: unknown) {
  setRole(role);
  mockApi({ [ENTITLEMENTS]: read });
  return render(
    <PlanGate feature="logistics_pipeline" featureLabel="The logistics pipeline"><p>LOGISTICS CONTENT</p></PlanGate>,
  );
}

afterEach(cleanup);

describe('money formatting', () => {
  it('formats integer cents exactly and refuses non-integers', () => {
    expect(formatCents(29900)).toBe('$299.00');
    expect(formatCents(149901)).toBe('$1,499.01');
    expect(formatCents(0)).toBe('$0.00');
    expect(formatCents(12.5)).toBeNull();
    expect(formatCents(-1)).toBeNull();
    expect(formatCents('29900')).toBeNull();
  });

  it('shows the Enterprise price as a range', () => {
    expect(monthlyPriceText(ENT)).toBe('$999.00 to $1,499.00');
    expect(monthlyPriceText(PRO)).toBe('$599.00');
  });
});

describe('PlanGate', () => {
  it('shows an upgrade prompt to a Starter owner instead of logistics', async () => {
    const container = await gate('owner', STARTER_READ);
    expect(container.textContent).not.toContain('LOGISTICS CONTENT');
    expect(container.textContent).toContain('The logistics pipeline is not in your current plan');
    expect(container.textContent).toContain('Professional');
    expect(container.textContent).toContain('$599.00 per month');
    expect(container.querySelector('a[href="/settings?tab=billing"]')).not.toBeNull();
  });

  it('tells a non-owner to ask the owner', async () => {
    const container = await gate('manager', STARTER_READ);
    expect(container.textContent).toContain('Ask the account owner to upgrade');
    expect(container.querySelector('a[href="/settings?tab=billing"]')).toBeNull();
  });

  it('shows the module when the plan includes it', async () => {
    const container = await gate('owner', { ...STARTER_READ, plan_id: 'professional', entitlements: PRO.entitlements, upgrades: [ENT] });
    expect(container.textContent).toContain('LOGISTICS CONTENT');
  });

  it('defers to the server when billing is off or the plan cannot be read', async () => {
    expect((await gate('owner', { ...STARTER_READ, billing_enabled: false })).textContent).toContain('LOGISTICS CONTENT');
    await cleanup();
    expect((await gate('owner', new Error('down'))).textContent).toContain('LOGISTICS CONTENT');
    await cleanup();
    expect((await gate('owner', { nonsense: true })).textContent).toContain('LOGISTICS CONTENT');
  });
});

describe('Settings billing plan features', () => {
  it('lists the cents-priced tiers with audience and Enterprise range', async () => {
    setRole('owner');
    mockApi({
      [SUBSCRIPTION]: { subscription: null, plan: null },
      [ENTITLEMENTS]: new Error('no plan'),
      [PLANS]: { plans: [
        { id: 'starter', name: 'Starter', price_monthly_cents: 29900, price_yearly_cents: 299000,
          audience: 'Distributors with $1M-$3M annual revenue', entitlement_labels: ['Dashboard'] },
        PRO, ENT,
      ] },
    });
    const container = await render(<BillingStatus redirect={() => {}} />);
    expect(container.textContent).toContain('$299.00 per month');
    expect(container.textContent).toContain('$599.00 per month');
    expect(container.textContent).toContain('$999.00 to $1,499.00 per month');
    expect(container.textContent).toContain('Distributors with $1M-$3M annual revenue');
  });

  it('shows what the plan includes and what an upgrade adds', async () => {
    setRole('owner');
    mockApi({
      [SUBSCRIPTION]: {
        subscription: { status: 'active', stripe_customer_id: 'cus_synthetic', stripe_subscription_id: 'sub_synthetic' },
        plan: { id: 'starter', name: 'Starter' },
      },
      [ENTITLEMENTS]: STARTER_READ,
    });
    const container = await render(<BillingStatus redirect={() => {}} />);
    expect(container.textContent).toContain('Included in your Starter plan');
    const pro = container.querySelector('[aria-label="Upgrade to Professional"]');
    expect(pro?.textContent).toContain('Adds: Full logistics pipeline');
    expect(pro?.textContent).not.toContain('Dashboard');
    expect(container.querySelector('[aria-label="Upgrade to Enterprise"]')?.textContent).toContain('API access');
    expect(container.textContent).toContain('use Manage subscription below');
  });

  it('names the right extras when some features are switched off on the server', async () => {
    setRole('owner');
    mockApi({
      [SUBSCRIPTION]: { subscription: null, plan: { id: 'professional', name: 'Professional' } },
      [PLANS]: { plans: [] },
      [ENTITLEMENTS]: {
        billing_enabled: true, plan_id: 'professional', plan: PRO, entitlements: ['dashboard', 'logistics_pipeline', 'finance'],
        upgrades: [{
          id: 'enterprise', name: 'Enterprise',
          entitlements: ['dashboard', 'logistics_pipeline', 'finance', 'support'],
          // Logistics is switched off, so it is not offered.
          offered_entitlements: ['dashboard', 'finance', 'support'],
          entitlement_labels: ['Dashboard', 'Finance workspace', 'Dedicated support'],
        }],
      },
    });
    const container = await render(<BillingStatus redirect={() => {}} />);
    const card = container.querySelector('[aria-label="Upgrade to Enterprise"]');
    expect(card?.textContent).toContain('Adds: Dedicated support');
    expect(card?.textContent).not.toContain('Finance workspace');
  });
});
