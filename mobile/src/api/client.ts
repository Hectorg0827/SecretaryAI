import * as SecureStore from 'expo-secure-store';
import { Platform } from 'react-native';
import { validatedApiBase } from './connectionConfig';

const TOKEN_KEY = 'secretary_access_token';
// Expo SecureStore is native-only. In a web preview, keep the bearer token in
// memory for this tab; never silently fall back to localStorage or expose it in
// a URL. A reload requires fresh authentication.
let webSessionToken: string | null = null;

// No unverified destination is allowed to receive an access token.
export let API_BASE = '';

export function setApiBase(url: string) {
  API_BASE = validatedApiBase(url, __DEV__);
}

export async function getToken(): Promise<string | null> {
  if (Platform.OS === 'web') return webSessionToken;
  return SecureStore.getItemAsync(TOKEN_KEY);
}

export async function setToken(token: string): Promise<void> {
  if (Platform.OS === 'web') {
    webSessionToken = token;
    return;
  }
  await SecureStore.setItemAsync(TOKEN_KEY, token);
}

export async function clearToken(): Promise<void> {
  if (Platform.OS === 'web') {
    webSessionToken = null;
    return;
  }
  await SecureStore.deleteItemAsync(TOKEN_KEY);
}

export async function tryRefresh(): Promise<string | null> {
  const current = await getToken();
  if (!current) return null;
  try {
    const res = await fetch(`${API_BASE}/auth/refresh`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ access_token: current }),
    });
    if (!res.ok) return null;
    const data = await res.json();
    const newToken: string = data.access_token;
    await setToken(newToken);
    return newToken;
  } catch {
    return null;
  }
}

const LOGOUT_TIMEOUT_MS = 5000;

/**
 * End the current session on the server, so a copy of its token stops working.
 *
 * An expired token can still be renewed for a while, and the server only
 * revokes a live one, so on a 401 it is renewed once and the new token revoked.
 * Nothing is stored here. Best effort: being offline must not block sign-out.
 */
export async function endServerSession(): Promise<void> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), LOGOUT_TIMEOUT_MS);
  const revoke = (bearer: string) => fetch(`${API_BASE}/auth/logout`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${bearer}` },
    signal: controller.signal,
  });
  try {
    const token = await getToken();
    if (!token || (await revoke(token)).status !== 401) return;
    const renewed = await fetch(`${API_BASE}/auth/refresh`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ access_token: token }),
      signal: controller.signal,
    });
    if (!renewed.ok) return;
    const { access_token: fresh } = await renewed.json();
    if (fresh) await revoke(fresh);
  } catch {
    // Unreachable or timed out: the caller still clears this device.
  } finally {
    clearTimeout(timer);
  }
}

export async function apiFetch<T>(
  path: string,
  options: RequestInit = {},
  retried = false,
): Promise<T> {
  const token = await getToken();
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...(options.headers as Record<string, string>),
  };
  if (token) headers['Authorization'] = `Bearer ${token}`;

  const res = await fetch(`${API_BASE}${path}`, { ...options, headers });

  if (res.status === 401 && !retried) {
    const newToken = await tryRefresh();
    if (newToken) return apiFetch<T>(path, options, true);
    throw new AuthError('Session expired. Please log in again.');
  }

  if (!res.ok) {
    throw toApiError(await res.text().catch(() => ''), res.status);
  }

  return res.json() as Promise<T>;
}

/** The server's own plain reason, plus the code and fields of a structured refusal. */
export function toApiError(body: string, status: number): ApiError {
  const fallback = `Request failed: ${status}`;
  try {
    const parsed = JSON.parse(body) as { detail?: unknown; message?: unknown };
    const { detail } = parsed;
    if (typeof detail === 'string') return new ApiError(detail, status);
    if (detail && typeof detail === 'object' && !Array.isArray(detail)) {
      const fields = detail as Record<string, unknown>;
      return new ApiError(typeof fields.message === 'string' ? fields.message : fallback, status,
        typeof fields.code === 'string' ? fields.code : undefined, fields);
    }
    if (typeof parsed.message === 'string') return new ApiError(parsed.message, status);
  } catch { /* not JSON */ }
  return new ApiError(fallback, status);
}

export class ApiError extends Error {
  constructor(message: string, public status: number, public code?: string, public detail?: Record<string, unknown>) {
    super(message);
    this.name = 'ApiError';
  }
}

export class AuthError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'AuthError';
  }
}

/** Complete `data:` lines of a Server-Sent Events text. `rest` is the unfinished tail. */
export function parseSse(text: string): { events: Record<string, unknown>[]; rest: string } {
  const lines = text.split('\n');
  const rest = lines.pop() ?? '';
  const events: Record<string, unknown>[] = [];
  for (const line of lines) {
    if (!line.startsWith('data: ')) continue;
    try {
      const value = JSON.parse(line.slice(6).trim()) as unknown;
      if (value && typeof value === 'object') events.push(value as Record<string, unknown>);
    } catch { /* keep-alive or [DONE] */ }
  }
  return { events, rest };
}

/**
 * Read a streamed answer on a phone.
 *
 * React Native's fetch has no readable body, so nothing would ever arrive.
 * XMLHttpRequest does deliver the text as it comes in.
 */
export async function* postStream(path: string, body: unknown): AsyncGenerator<Record<string, unknown>> {
  const open = (token: string | null) => {
    const queue: Record<string, unknown>[] = [];
    let wake: (() => void) | null = null;
    let finished = false;
    let failure: Error | null = null;
    let read = 0;
    let rest = '';
    const xhr = new XMLHttpRequest();
    const ping = () => { wake?.(); wake = null; };
    const take = (end: boolean) => {
      if (xhr.status < 200 || xhr.status >= 300) return;
      const text = xhr.responseText ?? '';
      const parsed = parseSse(rest + text.slice(read) + (end ? '\n' : ''));
      read = text.length;
      rest = parsed.rest;
      queue.push(...parsed.events);
      ping();
    };
    const fail = (error: Error) => { failure = error; finished = true; ping(); };
    xhr.open('POST', `${API_BASE}${path}`);
    xhr.setRequestHeader('Content-Type', 'application/json');
    xhr.setRequestHeader('Accept', 'text/event-stream');
    if (token) xhr.setRequestHeader('Authorization', `Bearer ${token}`);
    xhr.timeout = 300_000;
    xhr.onprogress = () => take(false);
    xhr.onload = () => {
      if (xhr.status < 200 || xhr.status >= 300) { fail(toApiError(xhr.responseText ?? '', xhr.status)); return; }
      take(true);
      finished = true;
      ping();
    };
    xhr.onerror = () => fail(new Error('Lion BI could not be reached. Check your connection and try again.'));
    xhr.ontimeout = () => fail(new Error('Lola took too long to answer. Please try again.'));
    xhr.send(JSON.stringify(body));
    return {
      abort: () => { if (!finished) xhr.abort(); },
      next: async (): Promise<Record<string, unknown> | null> => {
        for (;;) {
          const event = queue.shift();
          if (event) return event;
          if (failure) throw failure;
          if (finished) return null;
          await new Promise<void>((resolve) => { wake = resolve; });
        }
      },
    };
  };

  let stream = open(await getToken());
  try {
    let event: Record<string, unknown> | null;
    try {
      event = await stream.next();
    } catch (err) {
      const fresh = err instanceof ApiError && err.status === 401 ? await tryRefresh() : null;
      if (!fresh) throw err instanceof ApiError && err.status === 401
        ? new AuthError('Session expired. Please log in again.') : err;
      stream = open(fresh);
      event = await stream.next();
    }
    for (; event; event = await stream.next()) yield event;
  } finally {
    stream.abort();
  }
}
