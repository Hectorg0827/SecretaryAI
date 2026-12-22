import { describe, it, expect, beforeEach, vi } from 'vitest';

const invokeMock = vi.fn();
vi.mock('@tauri-apps/api/core', () => ({ invoke: (...a: any[]) => invokeMock(...a) }));

import { saveToken, clearToken } from './auth';
import {
  assertCanWrite, clearOfflineCopies, loadWithOffline, NoOfflineCopyError, offlineBannerText,
  onReconnect, OfflineWriteBlockedError, scopeFromToken,
} from './offline';

function jwt(payload: object): string {
  const b = (o: object) => btoa(JSON.stringify(o)).replace(/=+$/, '');
  return `${b({ alg: 'none' })}.${b(payload)}.sig`;
}
const TOKEN = jwt({ sub: 'user-1', company_id: 'company-1', role: 'owner' });
const SCOPE = 'user-1:company-1';

function setOnline(value: boolean) {
  Object.defineProperty(window.navigator, 'onLine', { configurable: true, get: () => value });
}

beforeEach(async () => {
  vi.unstubAllGlobals();
  invokeMock.mockReset();
  invokeMock.mockResolvedValue(undefined);
  setOnline(true);
  await clearToken();
  await saveToken(TOKEN);
  invokeMock.mockClear();
});

describe('offline scope', () => {
  it('binds copies to the signed-in user and company', () => {
    expect(scopeFromToken(TOKEN)).toBe(SCOPE);
    expect(scopeFromToken(null)).toBeNull();
    expect(scopeFromToken('garbage')).toBeNull();
    expect(scopeFromToken(jwt({ sub: 'a b;', company_id: 'c' }))).toBeNull();
  });
});

describe('loadWithOffline', () => {
  it('returns live data and keeps an encrypted local copy', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ revenue_mtd: '10.00' }), { status: 200 })));
    const result = await loadWithOffline('dashboard');
    expect(result.source).toBe('live');
    expect(result.data).toEqual({ revenue_mtd: '10.00' });
    const save = invokeMock.mock.calls.find(([cmd]) => cmd === 'save_offline_snapshot');
    expect(save?.[1]).toMatchObject({ kind: 'dashboard', scope: SCOPE, json: '{"revenue_mtd":"10.00"}' });
  });

  it('falls back to the saved copy when the server cannot be reached', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('Failed to fetch'); }));
    invokeMock.mockImplementation(async (cmd: string) => (cmd === 'load_offline_snapshot'
      ? { data: { alerts: [] }, fetched_at: '2026-12-21T08:00:00Z' } : undefined));
    const result = await loadWithOffline('inventory');
    expect(result).toEqual({ data: { alerts: [] }, source: 'offline', asOf: '2026-12-21T08:00:00Z' });
    expect(invokeMock).toHaveBeenCalledWith('load_offline_snapshot', { kind: 'inventory', scope: SCOPE });
  });

  it('does not touch the network when the computer is offline', async () => {
    setOnline(false);
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    invokeMock.mockImplementation(async (cmd: string) => (cmd === 'load_offline_snapshot'
      ? { data: [], fetched_at: '2026-12-21T08:00:00Z' } : undefined));
    expect((await loadWithOffline('accounts')).source).toBe('offline');
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('says plainly when there is no saved copy', async () => {
    setOnline(false);
    invokeMock.mockResolvedValue(null);
    await expect(loadWithOffline('briefing')).rejects.toBeInstanceOf(NoOfflineCopyError);
  });

  it('shows a server error instead of stale data when the server answered', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => new Response('{}', { status: 403 })));
    await expect(loadWithOffline('recent_chat')).rejects.toThrow('Server returned 403');
    expect(invokeMock.mock.calls.some(([cmd]) => cmd === 'load_offline_snapshot')).toBe(false);
    expect(invokeMock.mock.calls.some(([cmd]) => cmd === 'save_offline_snapshot')).toBe(false);
  });
});

describe('writes and reconnect', () => {
  it('refuses writes while offline and never queues them', () => {
    setOnline(false);
    expect(() => assertCanWrite()).toThrow(OfflineWriteBlockedError);
    expect(() => assertCanWrite()).toThrow(/Nothing was saved or queued/);
    setOnline(true);
    expect(() => assertCanWrite()).not.toThrow();
  });

  it('refreshes and syncs once when the connection comes back', () => {
    const refresh = vi.fn();
    const stop = onReconnect(refresh);
    window.dispatchEvent(new Event('online'));
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(invokeMock).toHaveBeenCalledWith('trigger_sync');
    stop();
    window.dispatchEvent(new Event('online'));
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it('clears local copies on request', async () => {
    await clearOfflineCopies();
    expect(invokeMock).toHaveBeenCalledWith('clear_offline_snapshots');
  });

  it('banner states the data age and that it is read-only', () => {
    const text = offlineBannerText('2026-12-21T08:00:00Z', new Date('2026-12-21T10:00:00Z'));
    expect(text).toMatch(/^Offline — data as of /);
    expect(text).toContain('(2 h ago)');
    expect(text).toContain('Read-only');
    expect(offlineBannerText('nope')).toContain('time unknown');
  });
});
