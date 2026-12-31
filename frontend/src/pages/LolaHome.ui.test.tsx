import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  summary: vi.fn(),
  refresh: vi.fn(),
  sendMessage: vi.fn(),
  beginContext: vi.fn(),
  role: 'owner',
}));

vi.mock('../lib/api', () => ({
  api: { get: mocks.get, dashboard: { summary: mocks.summary, refresh: mocks.refresh } },
}));
vi.mock('../hooks/useAuth', () => ({
  useAuth: () => ({
    role: mocks.role,
    hasPermission: (permission: string) => mocks.role === 'owner'
      || (mocks.role === 'viewer' && permission === 'view_dashboard'),
    canAccessChat: mocks.role === 'owner',
    canApprove: mocks.role === 'owner',
  }),
}));
vi.mock('../stores/chatStore', () => ({
  useChatStore: (selector: (state: { isStreaming: boolean; sendMessage: (text: string) => Promise<void>; beginContext: (context: unknown) => void }) => unknown) =>
    selector({ isStreaming: false, sendMessage: mocks.sendMessage, beginContext: mocks.beginContext }),
}));
vi.mock('../components/chat/ChatInterface', () => ({
  ChatInterface: ({ onBack }: { onBack?: () => void }) => (
    <div>Conversation connected{onBack && <button type="button" onClick={onBack}>Overview</button>}</div>
  ),
}));

import { LolaHome } from './LolaHome';

let root: Root | null = null;
let container: HTMLDivElement | null = null;

/** The "Do next" step that leads to the stock page. */
const stockStep = (node: HTMLElement) => node.querySelector('a[href="/inventory"]')?.closest('li')?.textContent ?? '';

async function renderHome() {
  container = document.createElement('div');
  document.body.append(container);
  root = createRoot(container);
  await act(async () => { root?.render(<MemoryRouter><LolaHome /></MemoryRouter>); });
  return container;
}

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  localStorage.clear();
  vi.clearAllMocks();
  mocks.role = 'owner';
  mocks.get.mockResolvedValue({ id: 'user-alpha', full_name: 'Synthetic User' });
  mocks.summary.mockResolvedValue({
    accounts: null, inventory_alerts: [], inventory_unassessed: null,
    pending_actions: 3, unread_emails: null,
    generated_at: '2026-11-11T15:00:00Z', snapshot_stale: true, cached: true,
  });
  mocks.sendMessage.mockResolvedValue(undefined);
});

afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  root = null;
  container?.remove();
  container = null;
});

describe('Lola-first homepage (synthetic data only)', () => {
  const button = (node: HTMLElement, text: string) =>
    Array.from(node.querySelectorAll('button')).find((b) => b.textContent === text) as HTMLButtonElement | undefined;
  const snapshot = (generated_at: string, alerts: number) => ({
    accounts: null, inventory_unassessed: 0, pending_actions: 0, unread_emails: null, snapshot_stale: false, cached: true,
    generated_at, inventory_alerts: Array.from({ length: alerts }, (_, i) => ({ item_id: String(i), product_name: `P${i}`,
      total_qty: 1, weeks_remaining: null, stock_status: 'low', needs_po: false })),
  });

  it('refreshes the numbers on request and waits for the new ones', async () => {
    vi.useFakeTimers();
    try {
      mocks.refresh.mockResolvedValue({ status: 'refresh_queued' });
      mocks.summary.mockResolvedValue(snapshot('2026-12-29T01:55:00Z', 0));
      const node = await renderHome();
      await act(async () => { button(node, 'Refresh now')?.click(); });
      expect(button(node, 'Updating…')?.disabled).toBe(true);
      await act(async () => { await vi.advanceTimersByTimeAsync(3000); }); // still the old summary
      expect(node.textContent).not.toContain('Updated just now');
      mocks.summary.mockResolvedValue(snapshot('2026-12-29T04:50:00Z', 29));
      await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
      expect(node.textContent).toContain('Updated just now');
      expect(stockStep(node)).toMatch(/\b29\b/);
      expect(mocks.refresh).toHaveBeenCalledTimes(1);
    } finally { vi.useRealTimers(); }
  });

  it('says so when the refresh fails, and keeps the old numbers', async () => {
    mocks.refresh.mockRejectedValue(new Error('503'));
    mocks.summary.mockResolvedValue(snapshot('2026-12-29T01:55:00Z', 4));
    const node = await renderHome();
    await act(async () => { button(node, 'Refresh now')?.click(); });
    expect(node.textContent).toContain('could not be updated');
    expect(stockStep(node)).toMatch(/\b4\b/);
  });

  it('does not offer a refresh to a role the server would refuse', async () => {
    mocks.role = 'viewer';
    expect(button(await renderHome(), 'Refresh now')).toBeUndefined();
  });

  it('opens with an off-by-default voice greeting and a central Lola assistant', async () => {
    const node = await renderHome();
    const orb = node.querySelector<HTMLButtonElement>('button[aria-label="Open Lola conversation"]');
    expect(orb).not.toBeNull();
    expect(orb?.querySelector('img')).toBeNull();
    expect(orb?.querySelector('.lola-orb__glass')).not.toBeNull();
    expect(orb?.querySelectorAll('.lola-orb__plasma')).toHaveLength(3);
    expect(node.querySelector('[aria-label="Automatic Lola voice greeting off"]')?.getAttribute('aria-pressed')).toBe('false');
    expect(localStorage.getItem('lionbi:lola:voice-greeting:user-alpha')).toBeNull();
    expect(node.textContent).toContain("I'm Lola");
  });

  it('persists opt-in only under the current authenticated user id', async () => {
    const node = await renderHome();
    const toggle = node.querySelector<HTMLButtonElement>('[aria-label="Automatic Lola voice greeting off"]');
    expect(toggle).not.toBeNull();
    await act(async () => { toggle?.click(); });
    expect(localStorage.getItem('lionbi:lola:voice-greeting:user-alpha')).toBe('on');
    expect(node.querySelector('[aria-label="Automatic Lola voice greeting on"]')).not.toBeNull();
    await act(async () => { node.querySelector<HTMLButtonElement>('[aria-label="Automatic Lola voice greeting on"]')?.click(); });
    expect(localStorage.getItem('lionbi:lola:voice-greeting:user-alpha')).toBe('off');
  });

  it('hands a suggested prompt to the existing authenticated chat and opens the conversation', async () => {
    const node = await renderHome();
    const prompt = [...node.querySelectorAll('button')].find((item) => item.textContent?.includes('What needs my attention?'));
    await act(async () => { prompt?.click(); });
    expect(mocks.sendMessage).toHaveBeenCalledWith('What needs my attention?');
    expect(node.querySelector('main[aria-label="Lola conversation workspace"]')).not.toBeNull();
    expect(node.querySelector('[role="dialog"][aria-label="Lola conversation"]')).toBeNull();
    expect(node.textContent).toContain('Conversation connected');
    const back = [...node.querySelectorAll('button')].find((button) => button.textContent?.includes('Overview'));
    await act(async () => { back?.click(); });
    expect(node.querySelector('main[aria-label="Lola conversation workspace"]')).toBeNull();
    expect(node.textContent).toContain("I'm Lola");
  });

  it('uses the main screen itself for orb activation rather than opening a second window', async () => {
    const node = await renderHome();
    const orb = node.querySelector<HTMLButtonElement>('button[aria-label="Open Lola conversation"]');
    await act(async () => { orb?.click(); });
    expect(node.querySelector('main[aria-label="Lola conversation workspace"]')).not.toBeNull();
    expect(node.querySelector('.lola-home__dialog-layer')).toBeNull();
    expect(node.querySelector('button[aria-label="Close Lola conversation"]')).toBeNull();
  });

  it('Home links directly to saved conversations without a duplicate sidebar chat page', async () => {
    const node = await renderHome();
    const history = [...node.querySelectorAll('button')].find((button) =>
      button.textContent?.includes('Past conversations'));
    expect(history).toBeDefined();
    await act(async () => { history?.click(); });
    expect(node.querySelector('main[aria-label="Lola conversation workspace"]')).not.toBeNull();
    expect(mocks.sendMessage).not.toHaveBeenCalled();
  });

  it('distinguishes unavailable business evidence from zero results', async () => {
    mocks.summary.mockRejectedValue(new Error('offline'));
    const node = await renderHome();
    expect(node.textContent).toContain('Business snapshot unavailable');
    // No list of things to do, and no all-clear either.
    expect(node.textContent).toContain('this list may be incomplete');
    expect(node.textContent).not.toContain('Nothing needs you right now');
    expect(node.textContent).toContain('This does not mean they are zero');
    expect(node.textContent).not.toContain('Inventory alerts 0');
  });

  it('does not offer chat or restricted workspaces to a view-only role', async () => {
    mocks.role = 'viewer';
    const node = await renderHome();
    expect(node.textContent).toContain('not yet enabled for this role');
    expect(node.querySelector('[aria-label="Send to Lola"]')).toBeNull();
    expect(node.textContent).not.toContain('Sales & accounts');
  });
});
