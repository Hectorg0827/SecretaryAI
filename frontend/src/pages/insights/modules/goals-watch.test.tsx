import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api } from '../../../lib/api';
import { findInsight } from '../registry';
import GoalsWatchInsight, { meta } from './goals-watch';
import BusinessHealthInsight from './business-health';

let root: Root | undefined;
let container: HTMLDivElement | undefined;

async function render(node: JSX.Element) {
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => { root?.render(<MemoryRouter>{node}</MemoryRouter>); });
  return container;
}

afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  root = undefined;
  container?.remove();
  vi.restoreAllMocks();
});

const GOALS = {
  goals: [
    { id: 'g1', title: 'Cañita $50k', goal_type: 'sales_target', status: 'active', deadline: '2026-12-31',
      brands: ['Cañita'], states: ['NJ'], blockers: [{ text: 'Label approval', resolved: false }], created_via: 'web',
      progress: { state: 'behind', actual: '1000.00', target: '50000', metric: 'net_sales', percent_complete: '2.0',
        expected_percent: '95.0', open_blockers: 1 } },
    { id: 'g2', title: 'Launch Cañita NJ', goal_type: 'launch', status: 'proposed', deadline: null,
      brands: [], states: [], blockers: [], created_via: 'chat', progress: null },
  ],
};

function mockGet(map: Record<string, unknown>) {
  return vi.spyOn(api, 'get').mockImplementation((path: string) => {
    const key = Object.keys(map).find((k) => path.startsWith(k));
    return key ? Promise.resolve(map[key]) as never : Promise.reject(new Error('unexpected'));
  });
}

describe('goals & watch insight', () => {
  it('registers for owners and managers only', () => {
    expect(findInsight(meta.slug, 'owner')).toBeTruthy();
    expect(findInsight(meta.slug, 'sales_rep')).toBeUndefined();
  });

  it('shows progress, blockers and lets the owner confirm a proposal and a finding', async () => {
    mockGet({
      '/api/leadership/goals': GOALS,
      '/api/leadership/watch-items': { watch_items: [], research_enabled: false },
      '/api/leadership/research/findings': { findings: [{ id: 'f1', title: 'NJ RTD bulletin',
        source_url: 'https://example.gov/a', verification_status: 'unverified' }] },
    });
    const post = vi.spyOn(api, 'post').mockResolvedValue({} as never);
    const el = await render(<GoalsWatchInsight />);
    expect(el.textContent).toContain('1000.00 of 50000');
    expect(el.textContent).toContain('Label approval');
    expect(el.textContent).toContain('Background research is switched off');
    const confirm = Array.from(el.querySelectorAll('button')).find((b) => b.textContent?.includes('Confirm goal'));
    await act(async () => { confirm?.click(); });
    expect(post).toHaveBeenCalledWith('/api/leadership/goals/g2/confirm', {});
    const confirmFinding = Array.from(el.querySelectorAll('button')).find((b) => b.textContent === 'Confirm');
    await act(async () => { confirmFinding?.click(); });
    expect(post).toHaveBeenCalledWith('/api/leadership/research/findings/f1/review', { decision: 'confirmed' });
  });

  it('shows an error instead of an empty list when goals fail', async () => {
    vi.spyOn(api, 'get').mockRejectedValue(new Error('This information is unavailable right now'));
    const el = await render(<GoalsWatchInsight />);
    expect(el.textContent).toContain('This information is unavailable right now');
  });
});

describe('business health insight', () => {
  it('shows unavailable figures honestly, bottlenecks and a what-if result', async () => {
    mockGet({
      '/api/leadership/health': {
        as_of: 'now', open_risks: [{ risk: '2 accounts at risk', source: 'snapshot', as_of: 'now' }],
        sales: { status: 'ok', sales_30d: '100.00', source: 'QuickBooks', as_of: 't' },
        margin: { status: 'unavailable', reason: 'No costs' },
        cash: { status: 'not_connected', reason: 'No bank connection' },
        receivables: { status: 'ok', open_receivables: '5.00', source: 'QB', as_of: 't' },
        stock: { status: 'ok', out_of_stock: 1, critical: 0, source: 'QB', as_of: 't' },
        accounts: { status: 'ok', at_risk: 2, source: 'QB', as_of: 't' },
      },
      '/api/leadership/bottlenecks': { ranked: [{ key: 'k', rank: 1, label: 'Actions waiting for approval', count: 3,
        past_threshold: 2, threshold_days: 2, oldest_age_days: 9, who_can_unblock: 'owner' }], unavailable: [] },
    });
    vi.spyOn(api, 'post').mockResolvedValue({ headline: 'Freight cost +10%', products: [], skipped: [],
      by_brand: [{ brand: 'Cañita', margin_pct: '35.0', new_margin_pct: '34.0', profit_change_90d: '-11.00' }],
      assumptions: ['Only freight changes.'], data_sources: ['landed'] } as never);
    const el = await render(<BusinessHealthInsight />);
    expect(el.textContent).toContain('$100.00');
    expect(el.textContent).toContain('No bank connection');
    expect(el.textContent).toContain('1. Actions waiting for approval');
    const form = el.querySelector('form');
    await act(async () => { form?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true })); });
    expect(el.textContent).toContain('-11.00');
    expect(el.textContent).toContain('Only freight changes.');
  });
});
