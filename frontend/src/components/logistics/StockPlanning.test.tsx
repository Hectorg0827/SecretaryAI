import React from 'react';
import { afterEach, describe, expect, it } from 'vitest';
import { StockPlanning, flagLabel } from './StockPlanning';
import { cleanup, mockApi, render, setRole } from './logisticsTestHarness';

afterEach(cleanup);

const PLAN = {
  skus: [{
    sku: 'RIOJA-12', name: 'Rioja Crianza', status: 'order_now', on_hand: '500', on_water: '1200.0000',
    on_order: '0', safety_stock: '51', safety_stock_basis: 'estimated_poisson_0.950', reorder_point: '651',
    days_cover_on_hand: '50.0', days_cover_with_inbound: '170.0', suggested_order_cases: '780',
    container_plan: { container: '40ft', count: 1, pallets: 13, capacity_pallets: 20, fill_pct: '65.0',
      top_up_cases: '420', note: '1 × 40ft container(s), 13 of 20 pallets (65.0% full).' },
    flags: ['slow_mover', 'aging_stock:L2026A'], notes: [],
  }],
};

describe('stock planning', () => {
  it('shows reorder point, safety stock, on-water stock and container fill', async () => {
    setRole('manager');
    mockApi({ '/api/logistics/inventory/plan': PLAN });
    const container = await render(<StockPlanning />);
    const text = container.textContent ?? '';
    expect(text).toContain('Rioja Crianza');
    expect(text).toContain('Order now');
    expect(text).toContain('1,200');
    expect(text).toContain('651');
    expect(text).toContain('(estimate)');
    expect(text).toContain('780 cases');
    expect(text).toContain('65.0% full');
    expect(text).toContain('Old stock (lot L2026A)');
  });

  it('shows an error, never an empty plan, when the read fails', async () => {
    setRole('manager');
    mockApi({ '/api/logistics/inventory/plan': new Error('Logistics is disabled on this server') });
    const container = await render(<StockPlanning />);
    expect(container.textContent).toContain('Logistics is disabled');
    expect(container.textContent).not.toContain('No products to plan yet.');
  });

  it('labels flags in plain language', () => {
    expect(flagLabel('expiring_soon:B7')).toBe('Expires soon (lot B7)');
    expect(flagLabel('dead_stock')).toBe('No sales');
  });
});

describe('logistics page stock planning tab', () => {
  it('opens the plan from its own tab', async () => {
    const { Logistics } = await import('../../pages/Logistics');
    const { button, click } = await import('./logisticsTestHarness');
    setRole('manager');
    const { get } = mockApi({ '/api/inventory/alerts': { alerts: [], count: 0 }, '/api/logistics/inventory/plan': PLAN });
    const container = await render(<Logistics />);
    expect(get).not.toHaveBeenCalledWith('/api/logistics/inventory/plan');
    await click(button(container, 'Stock Planning'));
    expect(get).toHaveBeenCalledWith('/api/logistics/inventory/plan');
    expect(container.textContent).toContain('Reorder point');
  });
});
