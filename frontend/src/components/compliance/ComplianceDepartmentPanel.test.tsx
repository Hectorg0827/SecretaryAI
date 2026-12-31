import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  listRules: vi.fn(), verifyRule: vi.fn(), calendar: vi.fn(), journey: vi.fn(),
  createJourneyItem: vi.fn(), excisedrafts: vi.fn(), csvUrl: vi.fn(),
  hasPermission: vi.fn(), official: vi.fn(), confirmOfficial: vi.fn(), lawWatch: vi.fn(), startLawWatch: vi.fn(),
  taxPeriods: vi.fn(), taxFromQuickBooks: vi.fn(), taxReport: vi.fn(), taxReportStatus: vi.fn(), taxProducts: vi.fn(), saveTaxProducts: vi.fn(),
  unfiledBrands: vi.fn(), startBrand: vi.fn(), noFileNeeded: vi.fn(), journeyStatus: vi.fn(), addCalendarEntry: vi.fn(), tradeCheck: vi.fn(),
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

const fee = { key: 'fee', title: 'New Jersey brand registration fee - wine', jurisdiction: 'US-NY', topic: 'alcohol', value: '$23', note: '',
  source_url: 'https://example.gov/fee', before: '$200', corrects: true, state: 'needs_confirmation' };

async function open(tab: string) {
  const button = Array.from(container!.querySelectorAll('button[role="tab"]')).find((b) => b.textContent === tab) as HTMLButtonElement;
  await act(async () => { button.click(); });
  await flush();
}
const button = (text: string) => Array.from(container!.querySelectorAll('button')).find((b) => b.textContent?.trim() === text) as HTMLButtonElement;

beforeEach(async () => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  vi.clearAllMocks();
  mocks.hasPermission.mockReturnValue(true);
  mocks.listRules.mockResolvedValue({ count: 1, status_counts: {}, rules: [seed], notice: 'Only verified rules are facts.' });
  mocks.calendar.mockResolvedValue({ today: '2026-12-22', entries: [], overdue_count: 0,
    needs_confirmation: [{ title: 'NY excise return due date - deadline not verified', source_url: 'https://example.gov' }] });
  mocks.official.mockResolvedValue({ rules: [fee], read_on: '2026-12-29', confirmed: 0, count: 1 });
  mocks.confirmOfficial.mockResolvedValue({ confirmed: 1 });
  mocks.lawWatch.mockResolvedValue({ running: true, topics: [{ topic: 'TTB', on: false, last_checked: null }] });
  mocks.taxPeriods.mockResolvedValue({ periods: [{ state: 'NY', period_start: '2026-11-01', period_end: '2026-11-30', due_on: '2026-12-20',
    deadline_confirmed: true, report_id: null, report_status: null }] });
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
  it('labels unverified seed rules as not confirmed, never as fact', async () => {
    await open('All rules');
    expect(container?.querySelector('[data-testid="rule-status"]')?.textContent).toBe('Not confirmed');
    expect(container?.textContent).toContain('official link');
  });

  it('requires an https link and a note before verifying', async () => {
    await open('All rules');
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
    expect(button('It matches')).toBeUndefined();
    await open('All rules');
    const verify = Array.from(container!.querySelectorAll('button')).find((b) => b.textContent === 'Verify');
    expect(verify).toBeUndefined();
  });

  it('confirms a rule only after its official page was opened', async () => {
    expect(container?.textContent).toContain('Lion BI had: $200');
    expect(button('It matches').disabled).toBe(true);
    const link = Array.from(container!.querySelectorAll('a')).find((a) => a.textContent === 'Open official page') as HTMLAnchorElement;
    link.addEventListener('click', (e) => e.preventDefault());
    await act(async () => { link.click(); });
    await act(async () => { button('It matches').click(); });
    await flush();
    expect(mocks.confirmOfficial).toHaveBeenCalledWith(['fee']);
  });

  it('shows what to fix instead of a tax total when a report has problems', async () => {
    mocks.taxFromQuickBooks.mockResolvedValue({ report: { id: 'd1', jurisdiction_code: 'US-NY', period_start: '2026-11-01', period_end: '2026-11-30',
      status: 'draft', lines: [], grand_total_tax_due: null, source_label: '', scope: 'state',
      blockers: [{ reason: 'product_details_missing', message: 'Rum: add alcohol %.' }] } });
    await open('Tax reports');
    await act(async () => { button('Build report').click(); });
    await flush();
    expect(container?.textContent).toContain('Rum: add alcohol %.');
    expect(button('Send for approval')).toBeUndefined();
    expect(button('Add product details')).toBeDefined();
  });

  it('moves a tracked item forward and saves its expiration date', async () => {
    mocks.journey.mockResolvedValue({ items: [{ id: 'j1', stage: 'labels', item_type: 'cola_application', title: 'COLA for Rum', status: 'in_progress',
      sku: null, jurisdiction_code: 'US', expires_on: '2027-05-01', reminder: null, checklist: [{ label: 'Artwork final', done: false }] }] });
    mocks.journeyStatus.mockResolvedValue({});
    await open('Tracker');
    await act(async () => { button('Update').click(); });
    const box = container!.querySelector('input[type="checkbox"]') as HTMLInputElement;
    await act(async () => { box.click(); });
    await act(async () => { button('Save').click(); });
    await flush();
    expect(mocks.journeyStatus).toHaveBeenCalledWith('j1', expect.objectContaining({
      expires_on: '2027-05-01', checklist: [{ label: 'Artwork final', done: true }] }));
  });
});
