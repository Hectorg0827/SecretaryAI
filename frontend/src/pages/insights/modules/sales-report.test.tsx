import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import { api } from '../../../lib/api';
import SalesReport, { meta } from './sales-report';

vi.mock('../../../lib/api', () => ({ api: { get: vi.fn(), put: vi.fn() } }));
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const report = {
  status: 'analysis_only', source: 'connected_data', requires_human_review: true,
  actions_executed: false, generated_at: '2026-11-29T00:00:00Z',
  period: { start: '2026-01-01', end: '2026-11-29' },
  prior_period: { start: '2025-01-01', end: '2025-11-29' },
  customers: [{ id: 'C1', name: 'Acme Liquors' }, { id: 'C2', name: 'Bay Wines' }],
  products: [
    { id: 'A', name: 'Reposado', sku: 'REP', brand: 'Casa Verde', brand_source: 'quickbooks', auto_brand: 'Casa Verde' },
    { id: 'B', name: 'Blanco', sku: '', brand: '', brand_source: 'none', auto_brand: null },
  ],
  reps: ['', 'Ana'],
  facts: [[0, 0, 0, 0, 1, 10000, 2], [0, 1, 1, 1, 0, 3000, 1], [1, 2, 0, 0, 1, 8000, 2]],
  rep_field: 'missing', brand_edits_available: true, can_edit_brands: true,
  invoice_count: 3, basis: 'Invoiced product lines.',
  quality: { invoices_used: 3, lines_skipped: 0, lines_without_rep: 1,
    products_brand_source: { override: 0, quickbooks: 1, none: 1 } },
};

let root: Root | undefined;
let container: HTMLDivElement | undefined;

async function render() {
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => { root?.render(<MemoryRouter><SalesReport /></MemoryRouter>); });
  return container;
}

async function click(el: Element | null | undefined) {
  await act(async () => { (el as HTMLElement).click(); });
}

const button = (scope: ParentNode, text: string) =>
  Array.from(scope.querySelectorAll('button')).find((b) => b.textContent?.trim().startsWith(text));

beforeEach(() => {
  vi.mocked(api.get).mockReset();
  vi.mocked(api.put).mockReset();
  vi.mocked(api.get).mockResolvedValue(report);
});

afterEach(async () => {
  await act(async () => root?.unmount());
  container?.remove();
});

describe('sales report insight', () => {
  it('is owner/manager only', () => {
    expect(meta.roles).toEqual(['owner', 'manager']);
  });

  it('loads year to date by default and shows highlights vs last year', async () => {
    const view = await render();
    const path = vi.mocked(api.get).mock.calls[0][0] as string;
    expect(path).toMatch(/^\/api\/insights\/sales-report\?start=\d{4}-01-01&end=\d{4}-\d{2}-\d{2}$/);
    const text = view.textContent ?? '';
    expect(text).toContain('Highlights');
    expect(text).toContain('$130');          // this period total
    expect(text).toContain('Last year $80');
    expect(text).toContain('1 new customers');
    expect(text).toContain('Sales Rep');      // missing-field setup notice
  });

  it('switches grouping and filters instantly without re-reading QuickBooks', async () => {
    const view = await render();
    await click(button(view, 'Brand'));
    expect(view.querySelector('tbody')?.textContent).toContain('Casa Verde');
    expect(view.querySelector('tbody')?.textContent).toContain('No brand');
    const rep = view.querySelector('select[aria-label="Rep"]') as HTMLSelectElement;
    await act(async () => {
      rep.value = 'Ana';
      rep.dispatchEvent(new Event('change', { bubbles: true }));
    });
    expect(view.querySelector('tbody')?.textContent).not.toContain('No brand');
    expect(vi.mocked(api.get)).toHaveBeenCalledTimes(1);
  });

  it('changing the period refetches for that range', async () => {
    const view = await render();
    await click(button(view, 'Last month'));
    expect(vi.mocked(api.get)).toHaveBeenCalledTimes(2);
  });

  it('saves a brand for a product without one and reloads', async () => {
    vi.mocked(api.put).mockResolvedValue({ item_id: 'B', brand: 'Sol Azul' });
    const view = await render();
    const input = view.querySelector('input[aria-label="Brand for Blanco"]') as HTMLInputElement;
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!;
      setter.call(input, 'Sol Azul');
      input.dispatchEvent(new Event('input', { bubbles: true }));
    });
    const save = Array.from(input.parentElement!.querySelectorAll('button')).find((b) => b.textContent === 'Save');
    await click(save);
    expect(api.put).toHaveBeenCalledWith('/api/insights/sales-report/brands', { item_id: 'B', brand: 'Sol Azul' });
    expect(vi.mocked(api.get)).toHaveBeenCalledTimes(2);
  });

  it('shows an error, not zeros, when QuickBooks is unavailable', async () => {
    vi.mocked(api.get).mockRejectedValue(new Error('QuickBooks sales history is unavailable'));
    const view = await render();
    expect(view.querySelector('[role="alert"]')?.textContent).toContain('unavailable');
    expect(view.textContent).not.toContain('Highlights');
  });
});
