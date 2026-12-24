import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('../../lib/api', () => ({ api: { get: mocks.get } }));

import { useLanguageStore } from '../../lib/i18n';
import { useChatStore } from '../../stores/chatStore';
import { AI_METER_PATH, AiMeter } from './AiMeter';

const meter = (overrides = {}) => ({
  percent_used: 25, your_percent: 5, limit_reached: false, resets_on: '2027-01-01', ...overrides,
});

let root: Root | undefined;
let container: HTMLDivElement;

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  vi.clearAllMocks();
  useLanguageStore.getState().setLang('en');
});
afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  root = undefined;
  container.remove();
  useLanguageStore.getState().setLang('en');
});

async function render() {
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => root?.render(<AiMeter />));
  return container;
}

describe('AI meter', () => {
  it("shows the team's use, the person's own share and the reset day", async () => {
    mocks.get.mockResolvedValue(meter());
    const node = await render();
    expect(mocks.get).toHaveBeenCalledWith(AI_METER_PATH);
    expect(node.textContent).toContain('25% used');
    expect(node.textContent).toContain('You: 5% · resets Jan 1');
    expect(node.querySelector('[role="progressbar"]')?.getAttribute('aria-valuenow')).toBe('25');
  });

  it('says when the allowance is used up, in Spanish too', async () => {
    useLanguageStore.getState().setLang('es');
    mocks.get.mockResolvedValue(meter({ percent_used: 100, limit_reached: true }));
    expect((await render()).querySelector('[role="alert"]')?.textContent).toContain('Agotada');
  });

  it('updates by itself right after Lola answers', async () => {
    vi.useFakeTimers();
    try {
      mocks.get.mockResolvedValue(meter({ percent_used: 0 }));
      const node = await render();
      await act(async () => useChatStore.setState({ isStreaming: true }));
      await act(async () => useChatStore.setState({ isStreaming: false }));
      mocks.get.mockResolvedValue(meter({ percent_used: 1 }));
      expect(node.textContent).toContain('0% used');
      await act(async () => { await vi.advanceTimersByTimeAsync(2_000); });
      expect(node.textContent).toContain('1% used');
    } finally {
      useChatStore.setState({ isStreaming: false });
      vi.useRealTimers();
    }
  });

  it('stays hidden with no limit or no answer', async () => {
    mocks.get.mockResolvedValue(meter({ percent_used: null }));
    expect((await render()).textContent).toBe('');
    await act(async () => root?.unmount());
    root = undefined;
    container.remove();
    mocks.get.mockRejectedValue(new Error('503'));
    expect((await render()).textContent).toBe('');
  });
});
