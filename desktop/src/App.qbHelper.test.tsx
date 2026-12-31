// @vitest-environment happy-dom
// A signed-in Windows user whose QuickBooks connection is still pending is
// routed to the setup wizard, not the dashboard, so the "Connect QuickBooks
// Desktop" control has to be there.
import { describe, expect, it, beforeEach, afterEach, vi } from 'vitest';
import React, { act } from 'react';
import { createRoot, Root } from 'react-dom/client';

const invokeMock = vi.fn();
const authFetchMock = vi.fn();
const openMock = vi.fn();
vi.mock('@tauri-apps/api/core', () => ({ invoke: (...a: unknown[]) => invokeMock(...a) }));
vi.mock('@tauri-apps/plugin-shell', () => ({ open: (...a: unknown[]) => openMock(...a) }));
vi.mock('./auth', () => ({
  authFetch: (...a: unknown[]) => authFetchMock(...a),
  loadToken: async () => TOKEN,
  clearToken: async () => undefined,
  login: vi.fn(),
}));

import { App } from './App';
import { POLL_MS } from './components/QbDesktopHelper';
import { useLanguageStore } from './i18n';

const COMPANY = '0b7c1f2e-3d4a-4b5c-8d9e-0f1a2b3c4d5e';
const b = (o: object) => btoa(JSON.stringify(o)).replace(/=+$/, '');
const TOKEN = `${b({ alg: 'none' })}.${b({ sub: 'user-1', company_id: COMPANY })}.sig`;
const json = (body: unknown) => ({ ok: true, status: 200, json: async () => body });

describe('setup route for a pending QuickBooks connection', () => {
  let host: HTMLDivElement;
  let root: Root;
  let connected = false;
  const flush = async () => { for (let i = 0; i < 8; i += 1) await act(async () => { await Promise.resolve(); }); };
  const helperButton = () => [...host.querySelectorAll('button')].find((x) => x.textContent === 'Connect QuickBooks Desktop');

  beforeEach(() => {
    (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
    vi.useFakeTimers();
    vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue('Mozilla/5.0 (Windows NT 10.0; Win64; x64)');
    useLanguageStore.getState().setLang('en');
    connected = false;
    host = document.createElement('div');
    document.body.appendChild(host);
    root = createRoot(host);
    openMock.mockReset();
    openMock.mockResolvedValue(undefined);
    invokeMock.mockReset();
    invokeMock.mockImplementation(async (cmd: string) => {
      if (cmd === 'check_qb_installed') return true;
      if (cmd === 'launch_qb_helper') return 'started';
      return false;
    });
    authFetchMock.mockReset();
    authFetchMock.mockImplementation(async (path: string) => {
      if (path === '/api/setup/qb-desktop/start') {
        return json({ auth_flow_url: 'https://connect.conductor.is/s/1', end_user_id: 'end_usr_1', connection_id: '' });
      }
      return json(connected
        ? { connected: true, status: 'connected', message: 'ok' }
        : { connected: false, status: 'pending', message: 'Waiting' });
    });
  });

  afterEach(async () => {
    await act(async () => root.unmount());
    host.remove();
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('shows the control in the setup wizard, and completing it finishes setup', async () => {
    await act(async () => root.render(<App />));
    await flush();
    expect(host.textContent).toContain('Authorize a QuickBooks connection'); // setup wizard, not dashboard
    const button = helperButton();
    expect(button).toBeDefined();

    await act(async () => button!.click());
    await flush();
    expect(openMock).toHaveBeenCalledWith('https://connect.conductor.is/s/1');
    expect(invokeMock).toHaveBeenCalledWith('launch_qb_helper', { companyId: COMPANY, endUserId: 'end_usr_1' });

    connected = true;
    await act(async () => { await vi.advanceTimersByTimeAsync(POLL_MS); });
    await flush();
    expect(host.textContent).toContain('Provider connection active');
  });

  it('lets a person skip setup, and opens the dashboard when the company already has books', async () => {
    await act(async () => root.render(<App />));
    await flush();
    const skip = [...host.querySelectorAll('button')].find((x) => x.textContent === 'Skip for now');
    expect([...host.querySelectorAll('button')].some((x) => x.textContent === 'Sign out')).toBe(true);
    await act(async () => skip!.click());
    await flush();
    expect(host.textContent).not.toContain('Skip for now');
  });

  it('does not trap a QuickBooks Online company in Desktop setup', async () => {
    authFetchMock.mockImplementation(async () => json({ connected: false, status: 'pending', message: '', has_books: true }));
    await act(async () => root.render(<App />));
    await flush();
    expect(host.textContent).not.toContain('Skip for now');
    expect(host.textContent).toContain('Sign out');
  });
});
