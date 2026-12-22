import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { WeeklyReportResponseV1 } from '../../lib/api';

const mocks = vi.hoisted(() => ({
  weekly: vi.fn(), pending: vi.fn(),
  toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
}));

vi.mock('../../lib/api', () => ({
  api: {
    briefing: { weekly: mocks.weekly },
    actions: { pending: mocks.pending, approve: vi.fn(), reject: vi.fn() },
  },
}));
vi.mock('../../hooks/useAuth', () => ({ useAuth: () => ({ canApprove: true }) }));
vi.mock('react-hot-toast', () => ({ default: mocks.toast }));

import { formatCurrency, formatDate, useLanguageStore } from '../../lib/i18n';
import { approvalNotice } from '../../lib/approvalStatus';
import { WeeklyReport } from './WeeklyReport';
import { PendingApprovals } from './PendingApprovals';
import { InventoryPanel } from './InventoryPanel';
import { compactMoney } from './SalesChart';

let root: Root | undefined;
let container: HTMLDivElement | undefined;

function weeklyFixture(): WeeklyReportResponseV1 {
  return {
    report: {
      status: 'ready',
      report_text: 'Las ventas subieron.',
      period_start: '2026-10-25',
      period_end: '2026-10-31',
      language: 'Spanish',
      source_quality: 'partial',
      generated_at: '2026-11-01T06:02:00Z',
      figures: {
        sales_this_week: 1500.5, invoices_this_week: 2, sales_prior_week: 800, invoices_prior_week: 1,
        sales_30d: 9000, accounts_total: 10, accounts_slowing: 2, accounts_at_risk: 1,
        accounts_dormant: 1, accounts_unscored: 0, inventory_critical: 1, inventory_low: 1,
        inventory_unassessed: 3,
      },
    },
    last_run: {
      status: 'succeeded', reason: null, period_start: '2026-10-25', period_end: '2026-10-31',
      attempted_at: '2026-11-01T06:02:00Z',
    },
  };
}

async function render(element: React.ReactElement) {
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => { root?.render(<MemoryRouter>{element}</MemoryRouter>); });
  await act(async () => { await Promise.resolve(); });
  return container;
}

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  vi.clearAllMocks();
  localStorage.clear();
  useLanguageStore.setState({ lang: 'en' });
  mocks.weekly.mockResolvedValue(weeklyFixture());
  mocks.pending.mockResolvedValue({ drafts: [{
    id: 'synthetic-draft', action_type: 'draft_purchase_order', status: 'pending',
    created_at: '2026-10-26T12:00:00Z', content: { vendor_name: 'Fixture vendor', subtotal: 1234.5 },
  }] });
});

afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  root = undefined;
  container?.remove();
  container = undefined;
  useLanguageStore.setState({ lang: 'en' });
});

describe('dashboard money formatting (display only, synthetic data)', () => {
  it('uses the active language for compact chart amounts', () => {
    expect(compactMoney('en', 1_234_567)).toBe('$1.2M');
    expect(compactMoney('en', 12_000)).toBe('$12K');
    expect(compactMoney('en', 950)).toBe('$950');
    const es = compactMoney('es', 1_234_567);
    expect(es).not.toBe(compactMoney('en', 1_234_567));
    expect(es).toMatch(/1\.2\s?M/);
    expect(es).toMatch(/USD|US\$|\$/);
  });

  it('shows the weekly report figures as USD in English and in Spanish', async () => {
    let node = await render(<WeeklyReport />);
    expect(node.textContent).toContain('$1,500.50 in sales this week (2 invoices)');

    await act(async () => { useLanguageStore.getState().setLang('es'); });
    node = container!;
    const text = node.textContent ?? '';
    expect(text).toContain('Informe semanal');
    expect(text).toContain(`${formatCurrency('es', 1500.5)} en ventas esta semana (2 facturas)`);
    expect(text).toContain(`frente a ${formatCurrency('es', 800)} la semana anterior`);
    expect(text).toContain('1 en riesgo y 1 inactivas de 10 cuentas');
    expect(text).toContain(formatDate('es', new Date(2026, 9, 25), { month: 'short', day: 'numeric', year: 'numeric' }));
    expect(text).toContain('Redactado por IA');
    expect(text).not.toContain('in sales this week');
    // The AI-written report body is shown exactly as stored.
    expect(text).toContain('Las ventas subieron.');
  });

  it('formats a purchase-order total in the active language', async () => {
    const node = await render(<PendingApprovals />);
    expect(node.textContent).toContain('$1,234.50');
    expect(node.textContent).toContain('Approve');

    await act(async () => { useLanguageStore.getState().setLang('es'); });
    const text = container!.textContent ?? '';
    expect(text).toContain(formatCurrency('es', 1234.5));
    expect(text).toContain('Proveedor:');
    expect(text).toContain('Orden de compra');
    const labels = [...container!.querySelectorAll('button')].map((b) => b.textContent?.trim());
    expect(labels).toEqual(expect.arrayContaining(['Aprobar', 'Rechazar']));
  });
});

describe('dashboard language switching (synthetic data)', () => {
  it('re-renders inventory alerts in Spanish without a reload', async () => {
    const node = await render(<InventoryPanel alerts={[{
      item_id: 'i1', product_name: 'Fixture Rye', stock_status: 'critical', total_qty: 1200,
      weeks_remaining: 1.25, needs_po: true,
    } as never]} unassessedCount={2} />);
    expect(node.textContent).toContain('Inventory Alerts');
    expect(node.textContent).toContain('1,200 units');
    expect(node.textContent).toContain('2 products not assessed');

    await act(async () => { useLanguageStore.getState().setLang('es'); });
    const text = container!.textContent ?? '';
    expect(text).toContain('Alertas de existencias');
    expect(text).toContain('unidades');
    expect(text).toContain('Crítico');
    expect(text).toContain('Sin OC');
    expect(text).toContain('Ver todo');
    expect(text).toContain('2 productos sin evaluar');
    expect(text).not.toContain('units');
  });

  it('gives approval notices in the chosen language', () => {
    const result = { draft_id: 'd', status: 'approved', execution_status: 'queued' } as never;
    expect(approvalNotice(result).message).toBe('Approved; execution is queued, not confirmed complete.');
    useLanguageStore.setState({ lang: 'es' });
    expect(approvalNotice(result).message).toContain('Aprobado; la ejecución está en cola');
  });
});
