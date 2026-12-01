import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  status: vi.fn(), get: vi.fn(),
}));
vi.mock('../../lib/api', () => ({
  api: { agent: { status: mocks.status }, get: mocks.get },
}));
vi.mock('../../hooks/useAuth', () => ({ useAuth: () => ({ role: 'owner' }) }));

import { useInboxStore } from '../../stores/inboxStore';
import { resetServerModulesCache } from '../../lib/modules';
import { Sidebar } from './Sidebar';

let root: Root | undefined;
let container: HTMLDivElement | undefined;

async function renderSidebar() {
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => {
    root?.render(<MemoryRouter><Sidebar /></MemoryRouter>);
  });
  return container;
}

function inboxBadge() {
  return container?.querySelector('[aria-label$="unread items in the last loaded Inbox page"]');
}

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  vi.clearAllMocks();
  resetServerModulesCache();
  mocks.status.mockResolvedValue({ connected: false });
  mocks.get.mockResolvedValue({ name: 'Synthetic owner' });
  vi.stubGlobal('matchMedia', vi.fn().mockReturnValue({
    matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn(),
  }));
  useInboxStore.setState({ unread_count: null, filter: 'all', items: [] });
});

afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  root = undefined;
  container?.remove();
  container = undefined;
  vi.unstubAllGlobals();
});

describe('sidebar badge source integrity (synthetic only)', () => {
  it('distinguishes a never-configured desktop agent from one that stopped responding', async () => {
    const node = await renderSidebar();
    expect(node.textContent).toContain('Agent not configured');
  });

  it('labels a past heartbeat without a current connection as offline', async () => {
    mocks.status.mockResolvedValue({ connected: false, last_seen: '2026-10-31T12:00:00Z' });
    const node = await renderSidebar();
    expect(node.textContent).toContain('Agent offline');
    expect(node.textContent).not.toContain('Agent not configured');
  });

  it('does not claim a count before Inbox loads or for a verified zero', async () => {
    await renderSidebar();
    expect(inboxBadge()).toBeNull();
    await act(async () => { useInboxStore.setState({ unread_count: 0 }); });
    expect(inboxBadge()).toBeNull();
  });

  it('shows the unfiltered loaded-page count but hides it for filtered and unknown reads', async () => {
    await renderSidebar();
    await act(async () => { useInboxStore.setState({ unread_count: 4 }); });
    expect(inboxBadge()?.getAttribute('aria-label')).toContain('4 unread items');
    await act(async () => { useInboxStore.setState({ filter: 'email', unread_count: 2 }); });
    expect(inboxBadge()).toBeNull();
    await act(async () => { useInboxStore.setState({ filter: 'all', unread_count: null }); });
    expect(inboxBadge()).toBeNull();
  });
});

describe('switched-off modules are hidden from the menu (plan step 1.6)', () => {
  function navLabels() {
    return Array.from(container?.querySelectorAll('nav a') ?? []).map((a) => a.textContent ?? '');
  }

  function serveModules(modules: unknown) {
    mocks.get.mockImplementation((path: string) => (
      path === '/api/settings/modules'
        ? Promise.resolve(modules)
        : Promise.resolve({ name: 'Synthetic owner' })));
  }

  it('hides Logistics and Compliance when the server has them off', async () => {
    serveModules({ logistics: false, compliance: false, computer_use: false });
    await renderSidebar();
    const labels = navLabels().join('|');
    expect(labels).not.toContain('Logistics');
    expect(labels).not.toContain('Compliance');
    expect(labels).toContain('Insights');
  });

  it('shows only the modules the server has switched on', async () => {
    serveModules({ logistics: true, compliance: false, computer_use: false });
    await renderSidebar();
    const labels = navLabels().join('|');
    expect(labels).toContain('Logistics');
    expect(labels).not.toContain('Compliance');
  });

  it('keeps them hidden when the module check fails', async () => {
    mocks.get.mockImplementation((path: string) => (
      path === '/api/settings/modules'
        ? Promise.reject(new Error('503'))
        : Promise.resolve({ name: 'Synthetic owner' })));
    await renderSidebar();
    const labels = navLabels().join('|');
    expect(labels).not.toContain('Logistics');
    expect(labels).not.toContain('Compliance');
  });
});
