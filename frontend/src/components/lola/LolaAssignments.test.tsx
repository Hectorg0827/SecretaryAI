import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import { expect, it, vi } from 'vitest';
import { LolaAssignments } from './LolaAssignments';

const mock = vi.hoisted(() => ({ get: vi.fn(), patch: vi.fn(), post: vi.fn() }));
vi.mock('../../lib/api', () => ({ api: mock }));
vi.mock('../../lib/i18n', () => ({ useT: () => ({ lang: 'en' }) }));

it('shows a review-only follow-up and scopes pause to the displayed revision', async () => {
  mock.get.mockResolvedValue([{
    id: 'a1', title: 'Test invoice', kind: 'invoice', state: 'active', mode: 'draft',
    revision: 3, history: [], cadence_hours: 6,
    finding: { code: 'overdue', attention: true, step: 'collect' },
  }]);
  mock.patch.mockResolvedValue({ updated: true });
  const host = document.createElement('div');
  const root = createRoot(host);
  try {
    await act(async () => { root.render(<MemoryRouter><LolaAssignments /></MemoryRouter>); });
    expect(host.querySelector('textarea')?.value).toContain('Could you confirm');
    const pause = Array.from(host.querySelectorAll('button')).find(b => b.textContent === 'Pause');
    expect(pause).toBeTruthy();
    await act(async () => { pause?.click(); });
    expect(mock.patch).toHaveBeenCalledWith('/api/leadership/assignments/a1', { action: 'pause', revision: 3 });
    expect(mock.post).not.toHaveBeenCalled();
  } finally {
    await act(async () => root.unmount());
  }
});

it('requires explicit confirmation before recording the displayed claim revision', async () => {
  mock.get.mockImplementation(async (path: string) => path.endsWith('my-preferences') ? null : [{
    id: 'c1', title: 'Test claim', kind: 'claim', state: 'active', mode: 'draft', revision: 7,
    history: [], cadence_hours: 24, finding: { code: 'approval', match: { supplier: 'Test supplier',
      method: 'credit', amount: '10.00', reference: 'C1', claim_number: 'BB-12345678', quickbooks_id: 'Q1' } },
  }]);
  mock.post.mockClear();
  const host = document.createElement('div');
  const root = createRoot(host);
  try {
    await act(async () => { root.render(<MemoryRouter><LolaAssignments /></MemoryRouter>); });
    async function click(label: string) {
      const button = Array.from(host.querySelectorAll('button')).find(b => b.textContent?.trim().startsWith(label));
      expect(button).toBeTruthy();
      await act(async () => { button?.click(); });
    }
    await click('Review settlement');
    await click('Cancel');
    expect(mock.post).not.toHaveBeenCalled();
    await click('Review settlement');
    await click('Approve and record settlement');
    expect(mock.post).toHaveBeenCalledWith('/api/leadership/assignments/c1/settle',
      { revision: 7, confirm: 'record_matched_settlement' });
  } finally {
    await act(async () => root.unmount());
  }
});
