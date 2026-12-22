import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), patch: vi.fn() }));
vi.mock('../lib/api', () => ({ api: { get: mocks.get, post: mocks.post, patch: mocks.patch } }));

import { Tasks } from './Tasks';
import { Knowledge } from './Knowledge';
import { OnboardingPage } from './OnboardingPage';
import { RoleHomePanel } from '../components/workspace/RoleHomePanel';

let root: Root | undefined;
let container: HTMLDivElement | undefined;

function token(role: string) {
  const payload = btoa(JSON.stringify({ role })).replace(/=+$/, '');
  return `x.${payload}.y`;
}

async function render(node: React.ReactNode, role: string) {
  localStorage.setItem('secretary_token', token(role));
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => root?.render(<MemoryRouter>{node}</MemoryRouter>));
  return container;
}

const TASK = { id: 't1', title: 'Count bay 3', details: '', assigned_to: 'u1', created_by: 'm1',
  source: 'lola_alert', source_ref: 'inv:1', status: 'open', priority: 'normal',
  due_at: '2026-12-23T17:00:00Z', remind_at: null, follow_up_of: null, completed_at: null };

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  vi.clearAllMocks();
});

afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  root = undefined;
  container?.remove();
  localStorage.clear();
});

describe('My tasks', () => {
  it('shows my tasks without a team view or assignee picker for staff', async () => {
    mocks.get.mockResolvedValue({ tasks: [TASK], summary: { open: 1, overdue: 0, due_this_week: 1 } });
    const view = await render(<Tasks />, 'warehouse');
    expect(view.textContent).toContain('Count bay 3');
    expect(view.textContent).toContain('from a Lola alert');
    expect(view.textContent).not.toContain('Show team view');
    expect(view.querySelector('select')).toBeNull();
    expect(mocks.get).toHaveBeenCalledWith('/api/workspace/tasks?scope=mine');
    expect(mocks.get).not.toHaveBeenCalledWith('/api/workspace/people');
    mocks.patch.mockResolvedValue({ ...TASK, status: 'done' });
    const done = [...view.querySelectorAll('button')].find((b) => b.textContent === 'Mark done')!;
    await act(async () => done.click());
    expect(mocks.patch).toHaveBeenCalledWith('/api/workspace/tasks/t1', { status: 'done' });
  });

  it('lets a manager switch to the team view and assign people', async () => {
    mocks.get.mockImplementation(async (path: string) => path.endsWith('/people')
      ? { people: [{ id: 'u1', full_name: 'Wes', role: 'warehouse' }] }
      : { tasks: [TASK], summary: { open: 1, overdue: 0, due_this_week: 0 } });
    const view = await render(<Tasks />, 'manager');
    expect(view.querySelector('select')?.textContent).toContain('Wes (warehouse)');
    const toggle = [...view.querySelectorAll('button')].find((b) => b.textContent === 'Show team view')!;
    await act(async () => toggle.click());
    expect(mocks.get).toHaveBeenCalledWith('/api/workspace/tasks?scope=team');
  });
});

describe('Task reminders', () => {
  it('shows when Lola last reminded the assignee, only on live tasks', async () => {
    mocks.get.mockResolvedValue({ tasks: [
      { ...TASK, id: 'r1', title: 'Reminded task', due_at: '2020-01-02T17:00:00Z', last_reminded_at: '2020-01-03T09:20:00Z' },
      { ...TASK, id: 'r2', title: 'Finished task', status: 'done', completed_at: '2020-01-04T00:00:00Z', last_reminded_at: '2020-01-03T09:20:00Z' },
      { ...TASK, id: 'r3', title: 'Never reminded', last_reminded_at: null },
    ], summary: { open: 2, overdue: 1, due_this_week: 0 } });
    const view = await render(<Tasks />, 'warehouse');
    const notes = [...view.querySelectorAll('li p[role="status"]')].map((p) => p.textContent);
    expect(notes).toHaveLength(1);
    expect(notes[0]).toContain('Lola reminded you on');
    expect(notes[0]).toContain('overdue');
  });
});

describe('Company knowledge', () => {
  it('shows Lola answers with sources and hides the editor from staff', async () => {
    mocks.get.mockImplementation(async (path: string) => path.endsWith('/knowledge')
      ? { documents: [{ id: 'd1', title: 'State registration', body: 'File with ABC', category: 'process', visible_roles: [] }], can_edit: false }
      : { templates: [], can_edit: false });
    mocks.post.mockResolvedValue({ answer: 'From your company documents:\n[1] State registration: File with ABC',
      citations: [{ ref: 1, doc_id: 'd1', title: 'State registration', category: 'process' }], grounded: true });
    const view = await render(<Knowledge />, 'compliance');
    expect(view.querySelector('form[aria-label="Add a document"]')).toBeNull();
    const input = view.querySelector<HTMLInputElement>('#kb-question')!;
    await act(async () => {
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!;
      setter.call(input, 'How do we do a state registration?');
      input.dispatchEvent(new Event('input', { bubbles: true }));
    });
    await act(async () => view.querySelector<HTMLFormElement>('form[aria-label="Ask Lola"]')!.requestSubmit());
    expect(mocks.post).toHaveBeenCalledWith('/api/workspace/lola/ask', { question: 'How do we do a state registration?' });
    expect(view.textContent).toContain('Sources: [1] State registration');
  });
});

describe('Getting started', () => {
  it('lists my checklist and company rules', async () => {
    mocks.get.mockResolvedValue({
      checklists: [{ assignment_id: 'a1', user_id: 'u1', start_date: '2026-12-01', total: 2, completed: 1,
        overdue: 0, percent: 50, items: [
          { key: 'k1', title: 'Read rules', kind: 'policy_ack', status: 'completed', due_on: '2026-12-02' },
          { key: 'k2', title: 'Receiving walk-through', kind: 'training', status: 'due_soon', due_on: '2026-12-24' }] }],
      company_rules: [{ id: 'r1', title: 'Safety first', body: 'Wear boots', category: 'company_rule', visible_roles: [] }],
    });
    mocks.post.mockResolvedValue({});
    const view = await render(<OnboardingPage />, 'warehouse');
    expect(view.textContent).toContain('1 of 2 done (50%)');
    expect(view.textContent).toContain('Safety first');
    const mark = [...view.querySelectorAll('button')].find((b) => b.textContent === 'Mark done')!;
    await act(async () => mark.click());
    expect(mocks.post).toHaveBeenCalledWith('/api/workspace/onboarding/assignments/a1/items/k2/complete', {});
  });
});

describe('Role home', () => {
  it('renders only the scoped section returned for the role', async () => {
    mocks.get.mockResolvedValue({
      config: { role: 'compliance', title: 'Compliance calendar', greeting: 'Coming due.', sections: [], data_scope: 'compliance_calendar', links: [] },
      data: { my_tasks: { summary: { open: 2, overdue: 1, due_this_week: 1 }, next: [] },
        compliance_calendar: { status: 'observed', items: [{ item_name: 'NY permit', state_code: 'NY', expiry_date: '2027-01-05' }], note: 'From stored dates.' } },
    });
    const view = await render(<RoleHomePanel />, 'compliance');
    expect(view.textContent).toContain('Compliance calendar');
    expect(view.textContent).toContain('NY permit · NY · expires 2027-01-05');
    expect(view.textContent).toContain('2 open, 1 overdue');
    expect(view.querySelector('[aria-label="My accounts"]')).toBeNull();
  });

  it('shows nothing when the home cannot be loaded', async () => {
    mocks.get.mockRejectedValue(new Error('403'));
    const view = await render(<RoleHomePanel />, 'viewer');
    expect(view.textContent).toBe('');
  });
});
