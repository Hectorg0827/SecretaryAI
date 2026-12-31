// @vitest-environment happy-dom
import { describe, expect, it, beforeEach, afterEach, vi } from 'vitest';
import React, { act } from 'react';
import { createRoot, Root } from 'react-dom/client';

const invokeMock = vi.fn();
const authFetchMock = vi.fn();
const loadTokenMock = vi.fn();
const openMock = vi.fn();
vi.mock('@tauri-apps/api/core', () => ({ invoke: (...a: unknown[]) => invokeMock(...a) }));
vi.mock('@tauri-apps/plugin-shell', () => ({ open: (...a: unknown[]) => openMock(...a) }));
vi.mock('../auth', () => ({
  authFetch: (...a: unknown[]) => authFetchMock(...a),
  loadToken: (...a: unknown[]) => loadTokenMock(...a),
}));

import QbDesktopHelper, { companyIdFromToken, MAX_POLLS, POLL_MS, safeAuthFlowUrl } from './QbDesktopHelper';
import { useLanguageStore } from '../i18n';

const COMPANY = '0b7c1f2e-3d4a-4b5c-8d9e-0f1a2b3c4d5e';
const b = (o: object) => btoa(JSON.stringify(o)).replace(/=+$/, '');
const TOKEN = `${b({ alg: 'none' })}.${b({ sub: 'user-1', company_id: COMPANY })}.sig`;
const WINDOWS_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36';
const MAC_UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36';

const json = (body: unknown, status = 200) => ({ ok: status < 400, status, json: async () => body });
const PENDING = json({ connected: false, status: 'pending', message: 'Waiting' });
const CONNECTED = json({ connected: true, status: 'connected', message: 'ok' });
const START = json({ auth_flow_url: 'https://connect.conductor.is/x', end_user_id: 'end_usr_abc123', connection_id: '' });

function routeFetch(statusQueue: unknown[], start: unknown = START) {
  authFetchMock.mockImplementation(async (path: string) => {
    if (path === '/api/setup/qb-desktop/start') return start;
    return statusQueue.length > 1 ? statusQueue.shift() : statusQueue[0];
  });
}

describe('Connect QuickBooks Desktop button', () => {
  let host: HTMLDivElement;
  let root: Root;

  const text = () => host.textContent ?? '';
  const state = () => host.querySelector('[role="status"]')?.getAttribute('data-state');
  const button = () => host.querySelector('button');
  const flush = async () => { for (let i = 0; i < 5; i += 1) await act(async () => { await Promise.resolve(); }); };
  const render = async () => { await act(async () => root.render(<QbDesktopHelper />)); await flush(); };
  const click = async () => { await act(async () => button()!.click()); await flush(); };
  const tick = async (ms = POLL_MS) => { await act(async () => { await vi.advanceTimersByTimeAsync(ms); }); await flush(); };

  function setUserAgent(ua: string) {
    vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue(ua);
  }

  beforeEach(() => {
    (globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
    vi.useFakeTimers();
    useLanguageStore.getState().setLang('en');
    host = document.createElement('div');
    document.body.appendChild(host);
    root = createRoot(host);
    invokeMock.mockReset();
    authFetchMock.mockReset();
    loadTokenMock.mockReset();
    openMock.mockReset();
    openMock.mockResolvedValue(undefined);
    loadTokenMock.mockResolvedValue(TOKEN);
    setUserAgent(WINDOWS_UA);
  });

  afterEach(async () => {
    await act(async () => root.unmount());
    host.remove();
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it('on a Mac it explains QuickBooks Desktop runs on Windows and offers no button', async () => {
    setUserAgent(MAC_UA);
    await render();
    expect(state()).toBe('unsupported');
    expect(text()).toContain('QuickBooks Desktop runs on Windows');
    expect(button()).toBeNull();
    expect(authFetchMock).not.toHaveBeenCalled();
    expect(invokeMock).not.toHaveBeenCalled();
  });

  it('on Windows starts idle with the button and does not start setup by itself', async () => {
    routeFetch([PENDING]);
    await render();
    expect(state()).toBe('idle');
    expect(button()?.textContent).toBe('Connect QuickBooks Desktop');
    expect(authFetchMock).not.toHaveBeenCalledWith('/api/setup/qb-desktop/start', expect.anything());
    expect(invokeMock).not.toHaveBeenCalled();
  });

  it('shows Connected straight away when QuickBooks is already linked', async () => {
    routeFetch([CONNECTED]);
    await render();
    expect(state()).toBe('connected');
    expect(text()).toContain('Connected.');
    expect(button()).toBeNull();
  });

  it('click: starts setup, launches the helper with only the validated ids, waits, then shows Connected', async () => {
    routeFetch([PENDING, PENDING, CONNECTED]);
    invokeMock.mockResolvedValue('started');
    await render();
    await click();

    expect(authFetchMock).toHaveBeenCalledWith('/api/setup/qb-desktop/start', { method: 'POST' });
    expect(openMock).toHaveBeenCalledWith('https://connect.conductor.is/x');
    expect(openMock.mock.invocationCallOrder[0]).toBeLessThan(invokeMock.mock.invocationCallOrder[0]);
    expect(invokeMock).toHaveBeenCalledTimes(1);
    expect(invokeMock).toHaveBeenCalledWith('launch_qb_helper', { companyId: COMPANY, endUserId: 'end_usr_abc123' });
    expect(state()).toBe('waiting');
    expect(text()).toContain('Waiting for QuickBooks');
    expect(button()).toBeNull();

    await tick(); // second status answer: still pending
    expect(state()).toBe('waiting');
    await tick(); // third: connected
    expect(state()).toBe('connected');
    expect(text()).toContain('Connected.');

    const calls = authFetchMock.mock.calls.length;
    await tick(POLL_MS * 3);
    expect(authFetchMock.mock.calls.length).toBe(calls); // polling stopped
  });

  it('treats an already-running helper the same as a fresh start', async () => {
    routeFetch([PENDING]);
    invokeMock.mockResolvedValue('already_running');
    await render();
    await click();
    expect(state()).toBe('waiting');
  });

  it('when the helper is not installed it says how to get it instead of failing silently', async () => {
    routeFetch([PENDING]);
    invokeMock.mockResolvedValue('not_installed');
    await render();
    await click();
    expect(state()).toBe('not_installed');
    expect(text()).toContain('not installed on this computer');
    expect(text()).toContain('Download for Windows (.exe)');
    expect(button()?.textContent).toBe('Try again');
    await tick(); // the help stays while waiting
    expect(state()).toBe('not_installed');
  });

  it('still reports Connected if Web Connector authorization finishes without the helper', async () => {
    const onConnected = vi.fn();
    routeFetch([PENDING, PENDING, CONNECTED]);
    invokeMock.mockResolvedValue('not_installed');
    await act(async () => root.render(<QbDesktopHelper onConnected={onConnected} />));
    await flush();
    await click();
    await tick();
    await tick();
    expect(state()).toBe('connected');
    expect(onConnected).toHaveBeenCalledTimes(1);
  });

  for (const [name, url] of [
    ['missing', undefined],
    ['http', 'http://connect.conductor.is/x'],
    ['javascript', 'javascript:alert(1)'],
    ['data', 'data:text/html,<script>alert(1)</script>'],
    ['credentials', 'https://user:pw@connect.conductor.is/x'],
    ['garbage', 'not a url'],
  ] as const) {
    it(`refuses a ${name} authorization link: clear error, nothing opened or launched, no waiting`, async () => {
      routeFetch([PENDING], json({ end_user_id: 'end_usr_abc123', ...(url ? { auth_flow_url: url } : {}) }));
      await render();
      await click();
      expect(state()).toBe('error');
      expect(text()).toContain('unsafe setup link');
      expect(openMock).not.toHaveBeenCalled();
      expect(invokeMock).not.toHaveBeenCalled();
      const calls = authFetchMock.mock.calls.length;
      await tick(POLL_MS * 2);
      expect(authFetchMock.mock.calls.length).toBe(calls);
    });
  }

  it('shows Error and launches nothing when the browser cannot open the page', async () => {
    routeFetch([PENDING]);
    openMock.mockRejectedValue(new Error('no browser'));
    await render();
    await click();
    expect(state()).toBe('error');
    expect(text()).toContain('Unable to open the provider setup page');
    expect(invokeMock).not.toHaveBeenCalled();
  });

  it('shows the Windows message when the native side reports another OS', async () => {
    routeFetch([PENDING]);
    invokeMock.mockResolvedValue('unsupported_os');
    await render();
    await click();
    expect(state()).toBe('unsupported');
    expect(text()).toContain('QuickBooks Desktop runs on Windows');
  });

  it('shows Error with the server message when the status check reports an error', async () => {
    routeFetch([PENDING, json({ connected: false, status: 'error', message: 'Could not reach QuickBooks.' })]);
    invokeMock.mockResolvedValue('started');
    await render();
    await click();
    await tick();
    expect(state()).toBe('error');
    expect(text()).toContain('Something went wrong');
    expect(text()).toContain('Could not reach QuickBooks.');
    expect(button()?.textContent).toBe('Try again');
  });

  it('shows Error and does not launch anything when setup fails', async () => {
    routeFetch([PENDING], json({ detail: 'nope' }, 502));
    await render();
    await click();
    expect(state()).toBe('error');
    expect(invokeMock).not.toHaveBeenCalled();
  });

  it('refuses a malformed setup id from the server without launching', async () => {
    routeFetch([PENDING], json({ end_user_id: '..\\evil & calc' }));
    await render();
    await click();
    expect(state()).toBe('error');
    expect(invokeMock).not.toHaveBeenCalled();
  });

  it('refuses to launch without a company id in the session', async () => {
    loadTokenMock.mockResolvedValue('not-a-jwt');
    routeFetch([PENDING]);
    await render();
    await click();
    expect(state()).toBe('error');
    expect(invokeMock).not.toHaveBeenCalled();
  });

  it('shows Error when the native launch fails', async () => {
    routeFetch([PENDING]);
    invokeMock.mockRejectedValue('Could not start the QuickBooks helper');
    await render();
    await click();
    expect(state()).toBe('error');
  });

  it('shows the plain-words reason when the helper cannot be registered', async () => {
    routeFetch([PENDING]);
    invokeMock.mockRejectedValue('Only an owner or manager can connect QuickBooks Desktop, and the QuickBooks Desktop helper must be switched on for your company.');
    await render();
    await click();
    expect(state()).toBe('error');
    expect(text()).toContain('Only an owner or manager can connect QuickBooks Desktop');
    expect(button()?.textContent).toBe('Try again');
  });

  it('only ever passes the company id and setup id to the native command (no code, token or server address)', async () => {
    routeFetch([PENDING]);
    invokeMock.mockResolvedValue('started');
    await render();
    await click();
    const [, args] = invokeMock.mock.calls[0];
    expect(Object.keys(args as object).sort()).toEqual(['companyId', 'endUserId']);
  });

  it('gives up waiting after the polling cap', async () => {
    routeFetch([PENDING]);
    invokeMock.mockResolvedValue('started');
    await render();
    await click();
    await tick(POLL_MS * MAX_POLLS);
    expect(state()).toBe('error');
  });

  it('shows Spanish text when Spanish is chosen', async () => {
    useLanguageStore.getState().setLang('es');
    routeFetch([PENDING]);
    await render();
    expect(button()?.textContent).toBe('Conectar QuickBooks Desktop');
  });
});

describe('safeAuthFlowUrl', () => {
  it('accepts plain https links only', () => {
    expect(safeAuthFlowUrl('https://connect.conductor.is/x?y=1')).toBe('https://connect.conductor.is/x?y=1');
    for (const bad of [undefined, null, 5, '', 'http://a.b', 'javascript:alert(1)', 'data:,x', 'file:///c:/x', 'https://u:p@a.b']) {
      expect(safeAuthFlowUrl(bad)).toBeNull();
    }
  });
});

describe('companyIdFromToken', () => {
  it('reads a UUID company id and rejects anything else', () => {
    expect(companyIdFromToken(TOKEN)).toBe(COMPANY);
    expect(companyIdFromToken(null)).toBeNull();
    expect(companyIdFromToken('garbage')).toBeNull();
    const bad = `${b({ alg: 'none' })}.${b({ company_id: 'company-1' })}.sig`;
    expect(companyIdFromToken(bad)).toBeNull();
  });
});
