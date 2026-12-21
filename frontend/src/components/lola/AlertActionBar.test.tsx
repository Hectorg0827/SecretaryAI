import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({ tap: vi.fn() }));
vi.mock('../../lib/alertActions', async (orig) => {
  const real = await orig<typeof import('../../lib/alertActions')>();
  return { ...real, alertActions: { ...real.alertActions, tap: mocks.tap } };
});

import { AlertActionBar } from './AlertActionBar';
import { FindingLines } from './FindingLines';
import { safeFindingHref } from '../../lib/alertActions';

let container: HTMLDivElement;
let root: Root;
beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  mocks.tap.mockReset();
});
afterEach(() => { act(() => root.unmount()); container.remove(); });

const click = async (label: string) => {
  const button = [...container.querySelectorAll('button')].find((b) => b.textContent === label);
  if (!button) throw new Error(`missing button ${label}`);
  await act(async () => { button.dispatchEvent(new MouseEvent('click', { bubbles: true })); });
};

describe('AlertActionBar', () => {
  it('shows all five one-tap actions and Do it queues for approval only', async () => {
    mocks.tap.mockResolvedValue({ action: 'do_it', status: 'queued_for_approval', draft_id: 'd1',
      message: 'Drafted. Nothing is sent until a person approves it in the inbox.' });
    act(() => root.render(<MemoryRouter><AlertActionBar source="feed" itemId="ev1" /></MemoryRouter>));
    const labels = [...container.querySelectorAll('button')].map((b) => b.textContent);
    expect(labels).toEqual(['Do it', 'Edit', 'Remind me later', 'Tell me more', 'Not relevant']);
    await click('Do it');
    expect(mocks.tap).toHaveBeenCalledWith({ source: 'feed', item_id: 'ev1', action: 'do_it' });
    expect(container.textContent).toContain('Nothing is sent until a person approves it');
    expect(container.textContent).toContain('Open approvals');
  });

  it('snoozes with a chosen time and hides Do it for legal findings', async () => {
    mocks.tap.mockResolvedValue({ action: 'snooze', status: 'snoozed', snooze_until: '2026-12-22T08:00:00Z' });
    act(() => root.render(<MemoryRouter><AlertActionBar source="compliance" itemId="c1" canAct={false} /></MemoryRouter>));
    expect(container.textContent).not.toContain('Do it');
    await click('Remind me later');
    await click('Tomorrow morning');
    expect(mocks.tap).toHaveBeenCalledWith({ source: 'compliance', item_id: 'c1', action: 'snooze',
      snooze_preset: 'tomorrow_morning' });
    expect(container.textContent).toContain('Lola will remind you');
  });

  it('renders a grounded explanation for Tell me more', async () => {
    mocks.tap.mockResolvedValue({ action: 'tell_me_more', status: 'explained', explanation: {
      summary: ['Gin is low', 'Lost orders', 'Draft a PO'], facts: [{ field: 'stock_status', value: 'low' }],
      sources: [{ label: 'Open Inventory', url: '/inventory', kind: 'record' }], urgency: 'routine',
      urgency_reason: 'routine update', relevance: { weight: '1.00', explanation: 'No feedback yet.' },
      needs_human_confirmation: false, confirmation_note: null, grounding: 'Built only from the stored record.',
      lola_prompt: 'x' } });
    act(() => root.render(<MemoryRouter><AlertActionBar source="inbox" itemId="alert:inv:9" /></MemoryRouter>));
    await click('Tell me more');
    expect(container.textContent).toContain('Gin is low');
    expect(container.textContent).toContain('stock status: low');
    expect(container.textContent).toContain('Built only from the stored record.');
  });
});

describe('FindingLines', () => {
  it('shows three lines, the needs-a-person flag and only safe links', () => {
    act(() => root.render(<FindingLines finding={{
      what_happened: 'TX permit expires in 10 days', why_it_matters: 'Sales can stop',
      suggested_step: 'Confirm with the regulator', needs_human_confirmation: true,
      confirmation_note: 'Needs a person to confirm: check the official source.',
      official_url: 'https://www.tabc.texas.gov/',
      sources: [{ label: 'Open Compliance', url: '/compliance', kind: 'record' },
        { label: 'Official source', url: 'https://www.tabc.texas.gov/', kind: 'official' },
        { label: 'Bad', url: 'javascript:alert(1)', kind: 'official' }],
    }} />));
    expect(container.textContent).toContain('Needs a person to confirm');
    const hrefs = [...container.querySelectorAll('a')].map((a) => a.getAttribute('href'));
    expect(hrefs).toEqual(['/compliance', 'https://www.tabc.texas.gov/']);
    expect(safeFindingHref('//evil.example')).toBeNull();
  });
});
