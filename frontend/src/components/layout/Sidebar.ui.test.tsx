import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  status: vi.fn(), get: vi.fn(), logout: vi.fn(), role: 'owner',
}));
vi.mock('../../lib/api', () => ({
  api: { agent: { status: mocks.status }, get: mocks.get, auth: { logout: mocks.logout } },
}));
vi.mock('../../hooks/useAuth', () => ({ useAuth: () => ({ role: mocks.role }) }));

import { useInboxStore } from '../../stores/inboxStore';
import { resetServerModulesCache } from '../../lib/modules';
import { AreaTabs } from './AreaTabs';
import { Sidebar } from './Sidebar';

let root: Root | undefined;
let container: HTMLDivElement | undefined;

/** The menu plus the tabs of the area at `path`, as the app shell shows them. */
async function renderSidebar(path = '/') {
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => {
    root?.render(<MemoryRouter initialEntries={[path]}><Sidebar /><AreaTabs /></MemoryRouter>);
  });
  return container;
}

function inboxBadge() {
  return container?.querySelector('[aria-label$="unread items in the last loaded Inbox page"]');
}

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  vi.clearAllMocks();
  mocks.role = 'owner';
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
    await renderSidebar('/inventory');
    const labels = navLabels().join('|');
    expect(labels).not.toContain('Logistics');
    expect(labels).not.toContain('Compliance');
    expect(labels).toContain('Inventory');
  });

  it('shows only the modules the server has switched on', async () => {
    serveModules({ logistics: true, compliance: false, computer_use: false });
    await renderSidebar('/inventory');
    const labels = navLabels().join('|');
    expect(labels).toContain('Logistics');
    expect(labels).not.toContain('Compliance');
  });

  it('keeps them hidden when the module check fails', async () => {
    mocks.get.mockImplementation((path: string) => (
      path === '/api/settings/modules'
        ? Promise.reject(new Error('503'))
        : Promise.resolve({ name: 'Synthetic owner' })));
    await renderSidebar('/inventory');
    const labels = navLabels().join('|');
    expect(labels).not.toContain('Logistics');
    expect(labels).not.toContain('Compliance');
  });
});

describe('short menu', () => {
  const menu = () => Array.from(container?.querySelectorAll('#secretaryai-sidebar a[href]') ?? [])
    .filter((a) => !a.classList.contains('lionbi-brand'));
  const tabs = () => Array.from(container?.querySelectorAll('.lion-area-tabs a') ?? []);

  it('keeps an owner to seven areas, All tools and Settings', async () => {
    await renderSidebar();
    expect(menu().map((a) => a.textContent)).toEqual(
      ['Home', 'Sales', 'Finance', 'Operations', 'Reports', 'To do', 'Team', 'All tools', 'Settings']);
    expect(tabs()).toEqual([]);
  });

  it('marks the area and the tab you are in', async () => {
    await renderSidebar('/finance/planning');
    expect(menu().filter((a) => a.getAttribute('aria-current')).map((a) => a.textContent)).toEqual(['Finance']);
    expect(tabs().map((a) => a.textContent)).toEqual(['Finance Workspace', 'Finance Planning', 'Bill Backs']);
    expect(tabs().filter((a) => a.getAttribute('aria-current')).map((a) => a.textContent)).toEqual(['Finance Planning']);
  });

  it('opens Reports at the command center and keeps its report library tab', async () => {
    await renderSidebar('/dashboard');
    const reports = menu().find((a) => a.textContent === 'Reports');
    expect(reports?.getAttribute('href')).toBe('/dashboard');
    expect(tabs().map((a) => [a.textContent, a.getAttribute('href')])).toEqual([
      ['Command center', '/dashboard'], ['Report library', '/insights'], ['Report Studio', '/report-studio'],
    ]);
  });

  it('names an area after its only screen', async () => {
    mocks.role = 'viewer';
    await renderSidebar();
    expect(menu().map((a) => a.textContent)).toEqual(['Home', 'Reports', 'Team Link', 'All tools', 'My Password']);
  });
});

describe('sidebar sign out', () => {
  const original = Object.getOwnPropertyDescriptor(window, 'location')!;
  afterEach(() => { Object.defineProperty(window, 'location', original); localStorage.clear(); });

  async function signOut() {
    const location = { href: '/' };
    Object.defineProperty(window, 'location', { configurable: true, value: location });
    localStorage.setItem('secretary_token', 'live-token');
    const node = await renderSidebar();
    const button = [...node.querySelectorAll('button')].find((b) => b.textContent?.includes('Sign out'))!;
    await act(async () => { button.click(); });
    return location;
  }

  it('ends the session on the server while the token is still available', async () => {
    let tokenWhenCalled: string | null = null;
    mocks.logout.mockImplementation(async () => { tokenWhenCalled = localStorage.getItem('secretary_token'); return true; });
    const location = await signOut();
    expect(mocks.logout).toHaveBeenCalledTimes(1);
    expect(tokenWhenCalled).toBe('live-token');
    expect(localStorage.getItem('secretary_token')).toBeNull();
    expect(location.href).toBe('/login');
  });

  it('still signs this device out when the server cannot be reached', async () => {
    mocks.logout.mockRejectedValue(new Error('offline'));
    const location = await signOut();
    expect(localStorage.getItem('secretary_token')).toBeNull();
    expect(location.href).toBe('/login');
  });
});
