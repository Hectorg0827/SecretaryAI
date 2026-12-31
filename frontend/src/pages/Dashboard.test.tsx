import { afterEach, describe, expect, it, vi } from 'vitest';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import { Dashboard } from './Dashboard';

vi.mock('../lib/api', () => ({ api: { dashboard: { summary: vi.fn().mockResolvedValue(null) } } }));
vi.mock('../components/layout/TopBar', () => ({ TopBar: () => null }));
vi.mock('../components/dashboard/SalesChart', () => ({ SalesChart: () => <div data-widget="sales" /> }));
vi.mock('../components/dashboard/MorningBriefing', () => ({ MorningBriefing: () => <div data-widget="briefing" /> }));
vi.mock('../components/dashboard/WeeklyReport', () => ({ WeeklyReport: () => <div data-widget="weekly" /> }));
vi.mock('../components/dashboard/EmailInbox', () => ({ EmailInbox: () => <div data-widget="email" /> }));
vi.mock('../components/dashboard/PendingApprovals', () => ({ PendingApprovals: () => <div data-widget="approvals" /> }));
vi.mock('../components/dashboard/ProactiveFeed', () => ({ ProactiveFeed: () => <div data-widget="feed" /> }));
vi.mock('../components/dashboard/WorkflowStatusPanel', () => ({ WorkflowStatusPanel: () => <div data-widget="workflow" /> }));
vi.mock('../components/dashboard/FollowUpNotes', () => ({ FollowUpNotes: () => <div data-widget="notes" /> }));
vi.mock('../components/dashboard/AccountHealthPanel', () => ({ AccountHealthPanel: () => null }));
vi.mock('../components/dashboard/InventoryPanel', () => ({ InventoryPanel: () => null }));
vi.mock('../components/ui/ConnectQuickBooks', () => ({ ConnectQuickBooks: () => null }));

let root: Root | undefined;
let container: HTMLDivElement | undefined;
async function render(role: string) {
  localStorage.setItem('secretary_token', 'header.' + btoa(JSON.stringify({ sub: 'u1', company_id: 'c1', role })) + '.signature');
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => root?.render(<MemoryRouter><Dashboard /></MemoryRouter>));
  return container;
}

afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  container?.remove();
  root = undefined;
  container = undefined;
  localStorage.clear();
});

describe('command center layout and existing access', () => {
  it.each(['owner', 'manager'])('shows the sales chart before the briefing for %s', async (role) => {
    const page = await render(role);
    const sales = page.querySelector('[data-widget="sales"]')!;
    const briefing = page.querySelector('[data-widget="briefing"]')!;
    expect(sales.compareDocumentPosition(briefing) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(briefing.closest('details')?.open).toBe(false);
    expect(page.querySelector('[data-widget="weekly"]')).not.toBeNull();
    expect(page.querySelector('[data-widget="email"]')).not.toBeNull();
    expect(page.querySelector('a[href="/insights"]')).not.toBeNull();
    expect(page.querySelector('a[href="/insights/sales-report"]')).not.toBeNull();
    expect(page.querySelector('a[href="/insights/goals-and-watch"]')).not.toBeNull();
    expect(page.querySelector('a[href="/insights/receivables"]')).not.toBeNull();
  });
  it.each(['sales_rep', 'back_office', 'viewer'])('does not mount admin-only widgets for %s', async (role) => {
    const page = await render(role);
    for (const widget of ['sales', 'briefing', 'weekly', 'email', 'workflow', 'notes', 'approvals', 'feed']) {
      expect(page.querySelector('[data-widget="' + widget + '"]')).toBeNull();
    }
    expect(Boolean(page.querySelector('a[href="/insights"]'))).toBe(role !== 'viewer');
    expect(page.querySelectorAll('a[href^="/insights/"]')).toHaveLength(0);
  });
});
