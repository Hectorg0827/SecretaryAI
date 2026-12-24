import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('../lib/api', () => ({ api: { get: mocks.get } }));

import { AI_USAGE_PATH, AiUsagePanel } from './AiUsagePanel';

const usage = (overrides = {}) => ({
  month: '2026-12-01', percent_used: 25, limit_reached: false, calls: 6,
  tasks: [{ task: 'chat', calls: 3 }, { task: 'classify_intent', calls: 3 }], ...overrides,
});

let root: Root | undefined;
let container: HTMLDivElement;

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  vi.clearAllMocks();
});
afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  root = undefined;
  container.remove();
});

async function render() {
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => root?.render(<AiUsagePanel />));
  return container;
}

describe('AI use panel', () => {
  it('shows the share used in plain words and no dollars unless the server sends them', async () => {
    mocks.get.mockResolvedValue(usage());
    const node = await render();
    expect(mocks.get).toHaveBeenCalledWith(AI_USAGE_PATH);
    expect(node.textContent).toContain("25% of this month's allowance used.");
    expect(node.textContent).toContain('Questions to Lola');
    expect(node.textContent).not.toContain('$');
  });

  it('shows cost when the server includes it', async () => {
    mocks.get.mockResolvedValue(usage({
      cost_usd: '50.0000', limit_usd: '200.0000', tasks: [{ task: 'chat', calls: 3, cost_usd: '49.0000' }],
    }));
    const node = await render();
    expect(node.textContent).toContain('Cost so far: $50.00 of $200.00.');
    expect(node.textContent).toContain('$49.00');
  });

  it('explains a used-up allowance', async () => {
    mocks.get.mockResolvedValue(usage({ percent_used: 100, limit_reached: true }));
    expect((await render()).querySelector('[role="alert"]')?.textContent).toContain('used up');
  });

  it('says so when usage cannot be read', async () => {
    mocks.get.mockRejectedValue(new Error('503'));
    expect((await render()).textContent).toContain('AI use is not available yet.');
  });
});
