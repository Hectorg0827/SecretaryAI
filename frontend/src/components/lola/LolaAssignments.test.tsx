import { fireEvent, render, screen, waitFor } from '@testing-library/react';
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
  render(<MemoryRouter><LolaAssignments /></MemoryRouter>);
  fireEvent.click(await screen.findByText('Test invoice'));
  expect(screen.getByDisplayValue(/Could you confirm/)).toBeTruthy();
  fireEvent.click(screen.getByText('Pause'));
  await waitFor(() => expect(mock.patch).toHaveBeenCalledWith('/api/leadership/assignments/a1',
    { action: 'pause', revision: 3 }));
  expect(mock.post).not.toHaveBeenCalled();
});
