import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import { api } from '../../../lib/api';
import { useLanguageStore } from '../../../lib/i18n';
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
  facts: [[0, 0, 0, 0, 1, 10000, 2, 3], [0, 1, 1, 1, 0, 3000, 1, 40], [1, 2, 0, 0, 1, 8000, 2, 3]],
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

async function choose(view: Element, label: string, value: string) {
  const el = view.querySelector(`select[aria-label="${label}"]`) as HTMLSelectElement;
  await act(async () => { el.value = value; el.dispatchEvent(new Event('change', { bubbles: true })); });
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
  useLanguageStore.setState({ lang: 'en' });
});

describe('sales report insight', () => {
  it('is owner/manager only', () => {
    expect(meta.roles).toEqual(['owner', 'manager']);
  });

  it('loads year to date by default and shows the headline vs last year', async () => {
    const view = await render();
    const path = vi.mocked(api.get).mock.calls[0][0] as string;
    expect(path).toMatch(/^\/api\/insights\/sales-report\?start=\d{4}-01-01&end=\d{4}-\d{2}-\d{2}$/);
    const text = view.textContent ?? '';
    expect(text).toContain('$130');          // this period total
    expect(text).toContain('+62.5% from $80 last year');
    expect(text).toContain('Sales by month');
    expect(text).toContain('New 1');          // Bay Wines did not buy last year
    expect(text).not.toContain('Sales Rep');  // setup help appears only when looking by rep
    await click(button(view, 'Rep'));
    expect(view.textContent).toContain('no “Sales Rep” field');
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
    await choose(view, 'Period', 'last_month');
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
    expect(view.textContent).not.toContain('$');
  });

  it('clicking a row shows what is behind it, and removing the filter undoes it', async () => {
    const view = await render();
    await click(button(view.querySelector('tbody')!, 'Acme Liquors'));
    expect(view.querySelector('thead')?.textContent).toContain('Product');
    expect(view.querySelector('tbody')?.textContent).toContain('Reposado');
    expect(view.querySelector('tbody')?.textContent).not.toContain('Blanco');
    expect(view.querySelector('[aria-label="Summary"]')?.textContent).toContain('$100');
    await click(view.querySelector('button[aria-label="Remove filter: Customer Acme Liquors"]'));
    expect(view.querySelector('tbody')?.textContent).toContain('Blanco');
    expect(vi.mocked(api.get)).toHaveBeenCalledTimes(1);
  });

  it('opens what has no brand', async () => {
    const view = await render();
    await click(button(view, 'Brand'));
    await click(button(view.querySelector('tbody')!, 'No brand'));
    expect(view.querySelector('tbody')?.textContent).toContain('Bay Wines');
    expect(view.querySelector('tbody')?.textContent).not.toContain('Acme');
  });

  it('is fully in Spanish when the app is', async () => {
    useLanguageStore.setState({ lang: 'es' });
    const view = await render();
    const text = view.textContent ?? '';
    expect(text).toContain('Informe de ventas');
    expect(text).toContain('Ventas por mes');
    expect(text).not.toMatch(/Last year|Customer|Sales|Search|Download/);
  });
});
