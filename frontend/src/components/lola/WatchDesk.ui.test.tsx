import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mock = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), upload: vi.fn() }));
vi.mock('../../lib/api', () => ({ api: mock }));
import { isWatchRequest, WatchDesk } from './WatchDesk';

const base = '/api/lola/watches';
const goal = 'Lola, watch NJ rules for RTDs';
const plan = { goal, state: 'NJ', topic: 'notices', hour: 8, focus: '', until: null };
const at = '2026-12-16T13:00:00Z';
const empty = { watches: [], briefing: [], extra: 0, as_of: at };
const item = {
  key: 'a1', title: 'New listing', body: 'Check scope', source: 'Agency',
  url: 'https://www.njoag.gov/', evidence: 'Listing changed', kind: 'notice',
  version: 'v1', created_at: at, status: 'open', urgent: false, rating: 0,
};
const withItem = (draft: string | null = null) => ({
  ...empty, briefing: [{ watch_id: 'w1', key: item.key }],
  watches: [{
    id: 'w1', revision: draft ? 4 : 3, plan, paused: false, stopped: false, due_at: at, sources: [],
    data: { checked_at: at, items: [{...item, draft}], coverage: {}, history: [], file: null, quote: null },
  }],
});
let root: Root;
let host: HTMLDivElement;
const clear = vi.fn();
const render = (request: {goal: string} | null = null) =>
  act(async () => { root.render(<WatchDesk request={request} onClear={clear} />); });
const click = (name: string) => act(async () => {
  const button = Array.from(host.querySelectorAll('button')).find(b => b.textContent === name);
  expect(button, name).toBeDefined();
  button!.click();
});

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  vi.resetAllMocks();
  localStorage.setItem('secretary_token', 'session-a');
  mock.get.mockResolvedValue(empty);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  localStorage.removeItem('secretary_token');
});

describe('Private briefing', () => {
  it('keeps regular questions in chat and recognizes English and Spanish requests', () => {
    expect(isWatchRequest(goal)).toBe(true);
    expect(isWatchRequest('Monitorea el inventario de NY')).toBe(true);
    expect(isWatchRequest('What should I watch in NJ?')).toBe(false);
  });

  it('previews without saving and requires a separate confirmation', async () => {
    mock.post.mockResolvedValueOnce(plan).mockResolvedValueOnce({id: 'w1'});
    await render({ goal });
    expect(mock.post).toHaveBeenCalledExactlyOnceWith(base + '/preview', { goal });
    expect(host.querySelector('textarea')?.value).toBe(goal);
    await click('Confirm watch');
    expect(mock.post).toHaveBeenLastCalledWith(base, { plan, request_id: expect.stringMatching(/^[\da-f-]{36}$/) });
    expect(clear).toHaveBeenCalledOnce();
    expect(host.textContent).toContain('Watch saved');
  });

  it('creates a private draft using the current revision and links evidence', async () => {
    mock.get.mockResolvedValueOnce(withItem()).mockResolvedValueOnce(withItem('Verify the affected product.'));
    await render();
    expect(host.querySelector('article a')?.getAttribute('href')).toBe(item.url);
    await click('Prepare checklist');
    expect(mock.post).toHaveBeenCalledExactlyOnceWith(base + '/w1/decide', {
      key: item.key, revision: 3, action: 'draft', content: undefined,
    });
    expect(host.querySelector<HTMLTextAreaElement>('article textarea')?.value).toBe('Verify the affected product.');
    expect(host.textContent).toContain('nothing sent');
    expect(host.textContent).not.toContain('Send email');
  });

  it('hides a previous private briefing after loss of access', async () => {
    mock.get.mockResolvedValueOnce(withItem('Private content')).mockRejectedValueOnce(new Error('Access denied'));
    await render();
    await click('Refresh');
    expect(host.querySelector('article')).toBeNull();
    expect(host.querySelector('[role=alert]')?.textContent).toContain('Access denied');
  });

  it('ignores a delayed preview from a different session', async () => {
    let deliver!: (v: typeof plan) => void;
    mock.post.mockReturnValueOnce(new Promise(resolve => { deliver = resolve; }));
    await render({ goal });
    await act(async () => {
      localStorage.setItem('secretary_token', 'session-b');
      window.dispatchEvent(new Event('storage'));
      deliver(plan);
    });
    expect(host.querySelector('textarea')).toBeNull();
    expect(host.textContent).not.toContain('Confirm watch');
  });
});
