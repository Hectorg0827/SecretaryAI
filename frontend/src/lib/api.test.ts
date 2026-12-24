import { describe, it, expect, beforeEach, vi, afterEach } from 'vitest';
import { api } from './api';

/**
 * Security-relevant behavior of the API client: on a 401 it silently refreshes
 * the token once and retries; if refresh fails it clears the token and bails.
 */

function jsonResponse(status: number, body: unknown): Response {
  return {
    status,
    ok: status >= 200 && status < 300,
    json: async () => body,
  } as unknown as Response;
}

describe('api client 401 → refresh flow', () => {
  beforeEach(() => {
    localStorage.setItem('secretary_token', 'old-token');
  });
  afterEach(() => {
    vi.restoreAllMocks();
    localStorage.clear();
  });

  it('refreshes and retries once, updating the stored token', async () => {
    const fetchMock = vi
      .fn()
      // 1) original request → 401
      .mockResolvedValueOnce(jsonResponse(401, { detail: 'expired' }))
      // 2) /auth/refresh → new token
      .mockResolvedValueOnce(jsonResponse(200, { access_token: 'new-token' }))
      // 3) retry → success
      .mockResolvedValueOnce(jsonResponse(200, { ok: true }));
    vi.stubGlobal('fetch', fetchMock);

    const result = await api.get<{ ok: boolean }>('/api/dashboard/summary');

    expect(result).toEqual({ ok: true });
    expect(localStorage.getItem('secretary_token')).toBe('new-token');
    // 2nd call is the refresh; 3rd carries the new bearer token.
    const retryInit = fetchMock.mock.calls[2][1];
    expect(retryInit.headers.Authorization).toBe('Bearer new-token');
  });

  it('clears the token and throws when refresh fails', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(jsonResponse(401, { detail: 'expired' }))
      // refresh fails
      .mockResolvedValueOnce(jsonResponse(401, { detail: 'nope' }));
    vi.stubGlobal('fetch', fetchMock);

    await expect(api.get('/api/dashboard/summary')).rejects.toThrow();
    expect(localStorage.getItem('secretary_token')).toBeNull();
  });
});

describe('hosted API errors and session boundaries', () => {
  it('uses a direct, canonical accounts list URL without relying on HTTP redirects', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(200, { accounts: [], total: 0 }));
    vi.stubGlobal('fetch', fetchMock);
    await expect(api.accounts.list()).resolves.toEqual({ accounts: [], total: 0 });
    expect(fetchMock.mock.calls[0][0]).toBe('/api/accounts/?limit=5000');
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    localStorage.clear();
  });

  it('uses same-origin URLs and displays failed login without refreshing or losing the form', async () => {
    localStorage.setItem('secretary_token', 'stale-token');
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(401, { detail: 'Invalid credentials' }));
    vi.stubGlobal('fetch', fetchMock);
    await expect(api.auth.login('pilot@example.test', 'incorrect')).rejects.toThrow('Invalid credentials');
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe('/auth/login');
  });

  it('submits a scoped second-factor session without re-sending the password', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(200, {
      access_token: 'synthetic-session', company_id: 'synthetic-tenant', role: 'owner', token_type: 'bearer',
    }));
    vi.stubGlobal('fetch', fetchMock);
    await api.auth.verify2fa('synthetic-pending', '123456');
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe('/auth/login');
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({
      pre_auth_token: 'synthetic-pending', totp_code: '123456',
    });
  });

  it('shows field-validation messages instead of object strings', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(422, {
      detail: [{ msg: 'Password must contain at least one number' }],
    })));
    await expect(api.post('/auth/register', {})).rejects.toThrow('Password must contain at least one number');
  });

  it.each([402, 403, 503])('keeps the refreshed session when the retry returns %s', async (status) => {
    localStorage.setItem('secretary_token', 'old-token');
    vi.stubGlobal('fetch', vi.fn()
      .mockResolvedValueOnce(jsonResponse(401, { detail: 'expired' }))
      .mockResolvedValueOnce(jsonResponse(200, { access_token: 'new-token' }))
      .mockResolvedValueOnce(jsonResponse(status, { detail: 'Operation unavailable' })));
    await expect(api.get('/api/dashboard/summary')).rejects.toThrow('Operation unavailable');
    expect(localStorage.getItem('secretary_token')).toBe('new-token');
  });

  it('accepts a successful response without a JSON body', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ status: 204, ok: true }));
    await expect(api.delete('/auth/qbo/disconnect')).resolves.toBeUndefined();
  });
});

describe('sign out', () => {
  beforeEach(() => { localStorage.setItem('secretary_token', 'live-token'); });
  afterEach(() => { vi.restoreAllMocks(); vi.useRealTimers(); localStorage.clear(); });

  it('revokes the current token on the server', async () => {
    const fetchMock = vi.fn().mockResolvedValue(jsonResponse(200, { status: 'logged_out' }));
    vi.stubGlobal('fetch', fetchMock);
    expect(await api.auth.logout()).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0];
    expect(url).toContain('/auth/logout');
    expect(init.method).toBe('POST');
    expect(init.headers.Authorization).toBe('Bearer live-token');
  });

  it('renews an expired token once and revokes the new one without storing it', async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(401, {}))
      .mockResolvedValueOnce(jsonResponse(200, { access_token: 'fresh-token' }))
      .mockResolvedValueOnce(jsonResponse(200, {}));
    vi.stubGlobal('fetch', fetchMock);
    expect(await api.auth.logout()).toBe(true);
    expect(fetchMock.mock.calls[1][0]).toContain('/auth/refresh');
    expect(fetchMock.mock.calls[2][0]).toContain('/auth/logout');
    expect(fetchMock.mock.calls[2][1].headers.Authorization).toBe('Bearer fresh-token');
    expect(localStorage.getItem('secretary_token')).toBe('live-token');
  });

  it('reports an unconfirmed sign out instead of claiming success', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(jsonResponse(503, {})));
    expect(await api.auth.logout()).toBe(false);
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('offline')));
    expect(await api.auth.logout()).toBe(false);
  });

  it('gives up waiting for a server that never answers', async () => {
    vi.useFakeTimers();
    vi.stubGlobal('fetch', vi.fn((_url: string, init: RequestInit) => new Promise((_resolve, reject) => {
      init.signal?.addEventListener('abort', () => reject(new Error('aborted')));
    })));
    const result = api.auth.logout();
    await vi.advanceTimersByTimeAsync(5000);
    expect(await result).toBe(false);
  });
});
