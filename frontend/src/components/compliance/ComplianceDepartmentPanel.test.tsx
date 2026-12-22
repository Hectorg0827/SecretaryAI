import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  listRules: vi.fn(), verifyRule: vi.fn(), calendar: vi.fn(), journey: vi.fn(),
  createJourneyItem: vi.fn(), excisedrafts: vi.fn(), csvUrl: vi.fn(),
  hasPermission: vi.fn(),
}));
vi.mock('../../lib/complianceDepartmentApi', () => ({ complianceDepartmentApi: mocks }));
vi.mock('../../hooks/useAuth', () => ({ useAuth: () => ({ hasPermission: mocks.hasPermission }) }));

import { ComplianceDepartmentPanel } from './ComplianceDepartmentPanel';

let root: Root | undefined;
let container: HTMLDivElement | undefined;

async function flush() {
  for (let i = 0; i < 5; i += 1) {
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
  }
}

const seed = {
  id: 'r1', rule_key: 'excise_rate', rule_kind: 'excise_rate', jurisdiction_code: 'US-NY',
  product_category: 'wine', title: 'NY wine rate', scope: 'shared_seed', value_decimal: '0.30',
  value_unit: 'USD_per_wine_gallon', value_text: null, source_url: 'https://example.gov',
  last_checked_at: null, status: 'unverified', effective_status: 'unverified',
  usable_as_fact: false, next_recheck_due: null, version: 1,
};

beforeEach(async () => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  vi.clearAllMocks();
  mocks.hasPermission.mockReturnValue(true);
  mocks.listRules.mockResolvedValue({ count: 1, status_counts: {}, rules: [seed], notice: 'Only verified rules are facts.' });
  mocks.calendar.mockResolvedValue({ today: '2026-12-22', entries: [], overdue_count: 0,
    needs_confirmation: [{ title: 'NY excise return due date - deadline not verified', source_url: 'https://example.gov' }] });
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => { root?.render(<ComplianceDepartmentPanel />); });
  await flush();
});

afterEach(() => {
  act(() => root?.unmount());
  container?.remove();
});

describe('ComplianceDepartmentPanel', () => {
  it('labels unverified seed rules as not confirmed, never as fact', () => {
    expect(container?.querySelector('[data-testid="rule-status"]')?.textContent).toBe('Not confirmed');
    expect(container?.textContent).toContain('official link');
  });

  it('requires an https link and a note before verifying', async () => {
    const verify = Array.from(container!.querySelectorAll('button')).find((b) => b.textContent === 'Verify');
    await act(async () => { verify?.click(); });
    const submit = Array.from(container!.querySelectorAll('button'))
      .find((b) => b.textContent?.startsWith('I checked')) as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
    expect(mocks.verifyRule).not.toHaveBeenCalled();
  });

  it('shows unverified deadlines under needs confirmation in the calendar', async () => {
    const tab = Array.from(container!.querySelectorAll('button')).find((b) => b.textContent === 'Calendar');
    await act(async () => { tab?.click(); });
    await flush();
    expect(container?.textContent).toContain('Needs a person to confirm');
    expect(container?.textContent).toContain('deadline not verified');
  });

  it('hides the verify action from people without approval rights', async () => {
    mocks.hasPermission.mockReturnValue(false);
    await act(async () => { root?.render(<ComplianceDepartmentPanel key="x" />); });
    await flush();
    const verify = Array.from(container!.querySelectorAll('button')).find((b) => b.textContent === 'Verify');
    expect(verify).toBeUndefined();
  });
});
