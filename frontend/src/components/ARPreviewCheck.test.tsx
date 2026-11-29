import React from 'react';
import { afterEach, describe, expect, it } from 'vitest';
import { ARPreviewCheck } from './ARPreviewCheck';
import { button, cleanup, click, mockApi, render } from './logistics/logisticsTestHarness';

const PATH = '/api/finance/ar-payment-preview';
const ALIGNED = {
  source_system: 'qbo_sandbox', source_quality: 'partial', as_of: '2026-11-28',
  status: 'aligned_not_certified', reason: 'other_adjustments_or_missing_links_possible',
  invoice_count: 31, linked_invoice_count: 11, variance_invoice_count: 0,
  partially_paid_invoice_count: 2, unapplied_payment_count: 1, credit_memo_count: 3,
  accounting_reconciled: false, financial_write_authorized: false,
};

afterEach(cleanup);

describe('ARPreviewCheck', () => {
  it('does not call the backend until the owner clicks', async () => {
    const { get } = mockApi({ [PATH]: ALIGNED });
    await render(<ARPreviewCheck />);
    expect(get).not.toHaveBeenCalled();
  });

  it('shows read-only counts and the non-certified status', async () => {
    const { get } = mockApi({ [PATH]: ALIGNED });
    const view = await render(<ARPreviewCheck />);
    await click(button(view, 'Run receivables check'));
    expect(get).toHaveBeenCalledWith(PATH);
    const text = view.textContent ?? '';
    expect(text).toContain('not an accounting certification');
    expect(text).toContain('Invoices in QuickBooks (all, paid and unpaid)31');
    expect(text).toContain('Payments not applied to any invoice1');
    expect(text).toContain('Credit memos in QuickBooks3');
    expect(text).not.toMatch(/\$/);
  });

  it('shows dashes, not zeros, when coverage was not confirmed', async () => {
    mockApi({ [PATH]: { ...ALIGNED, status: 'not_assessed', reason: 'complete_source_coverage_unverified',
      invoice_count: null, linked_invoice_count: null, variance_invoice_count: null,
      partially_paid_invoice_count: null, unapplied_payment_count: null, credit_memo_count: null } });

    const view = await render(<ARPreviewCheck />);
    await click(button(view, 'Run receivables check'));
    const text = view.textContent ?? '';
    expect(text).toContain('no counts are shown');
    expect(text).toContain('Invoices in QuickBooks (all, paid and unpaid)—');
  });

  it.each([
    ['HTTP 404', 'not switched on'],
    ['HTTP 403', 'Only the company owner'],
    ['HTTP 429', 'wait a minute'],
    ['HTTP 503', 'Nothing was changed'],
  ])('maps %s to a plain message', async (code, expected) => {
    mockApi({ [PATH]: new Error(`Request failed (${code}). Please try again.`) });
    const view = await render(<ARPreviewCheck />);
    await click(button(view, 'Run receivables check'));
    expect(view.querySelector('[role="alert"]')?.textContent).toContain(expected);
  });
});
