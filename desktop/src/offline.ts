/**
 * Offline mode for the desktop app.
 *
 * - Reads: each screen loads live data; every good live answer is also kept as
 *   an encrypted local copy (Rust `save_offline_snapshot`, AES-256-GCM, bound to
 *   the signed-in user). When the server cannot be reached, the last copy is
 *   shown with its age ("Offline — data as of …").
 * - Writes: NOT queued. While offline every write (approvals, drafts, changes)
 *   is refused up front, so nothing can bypass the server's approval checks
 *   later. The user repeats the action once the connection is back.
 * - Reconnect: when the browser reports `online` again, registered screens
 *   reload and the QuickBooks background sync is triggered once.
 */
import { invoke } from '@tauri-apps/api/core';
import { authFetch, currentToken, loadToken } from './auth';

export const OFFLINE_SOURCES = {
  dashboard: '/api/dashboard/summary',
  accounts: '/api/accounts',
  inventory: '/api/inventory',
  briefing: '/api/briefing/today',
  recent_chat: '/api/chat/conversations',
} as const;

export type OfflineKind = keyof typeof OFFLINE_SOURCES;

export type Loaded<T = unknown> = {
  data: T;
  /** 'live' = fresh from the server; 'offline' = the local encrypted copy. */
  source: 'live' | 'offline';
  /** ISO time the data was fetched from the server. */
  asOf: string;
};

export class OfflineWriteBlockedError extends Error {
  constructor() {
    super('You are offline. Approvals and changes are paused until the connection is back. Nothing was saved or queued.');
    this.name = 'OfflineWriteBlockedError';
  }
}

export class NoOfflineCopyError extends Error {
  constructor() {
    super('You are offline and there is no saved copy of this screen yet.');
    this.name = 'NoOfflineCopyError';
  }
}

/** Identity the local copy is bound to: "<user>:<company>" from the token. */
export function scopeFromToken(token: string | null): string | null {
  if (!token) return null;
  try {
    const part = token.split('.')[1] ?? '';
    const json = JSON.parse(atob(part.replace(/-/g, '+').replace(/_/g, '/')));
    const sub = String(json?.sub ?? '');
    const company = String(json?.company_id ?? '');
    const scope = `${sub}:${company}`;
    return sub && company && /^[A-Za-z0-9_:-]{3,200}$/.test(scope) ? scope : null;
  } catch {
    return null;
  }
}

export function isOnline(): boolean {
  return typeof navigator === 'undefined' || navigator.onLine !== false;
}

/** Call before any write. Throws instead of queuing when offline. */
export function assertCanWrite(): void {
  if (!isOnline()) throw new OfflineWriteBlockedError();
}

function isNetworkFailure(error: unknown): boolean {
  return error instanceof TypeError || !isOnline();
}

async function scope(): Promise<string | null> {
  return scopeFromToken(currentToken() ?? (await loadToken()));
}

/** Load one read-only screen, falling back to the local encrypted copy. */
export async function loadWithOffline<T = unknown>(kind: OfflineKind): Promise<Loaded<T>> {
  let networkError: unknown = null;
  if (isOnline()) {
    try {
      const res = await authFetch(OFFLINE_SOURCES[kind]);
      if (!res.ok) throw new Error(`Server returned ${res.status}`);
      const data = (await res.json()) as T;
      const asOf = new Date().toISOString();
      const s = await scope();
      if (s) {
        // Best effort: a failed save must never break the live screen.
        await invoke('save_offline_snapshot', {
          kind, scope: s, json: JSON.stringify(data), fetchedAt: asOf,
        }).catch(() => undefined);
      }
      return { data, source: 'live', asOf };
    } catch (error) {
      if (!isNetworkFailure(error)) throw error; // server answered: show its error
      networkError = error;
    }
  }
  const s = await scope();
  const copy = s
    ? await invoke<{ data: T; fetched_at: string } | null>('load_offline_snapshot', { kind, scope: s })
      .catch(() => null)
    : null;
  if (copy && typeof copy.fetched_at === 'string') {
    return { data: copy.data, source: 'offline', asOf: copy.fetched_at };
  }
  throw networkError instanceof Error && isOnline() ? networkError : new NoOfflineCopyError();
}

/** Remove all local copies (used on sign-out). */
export async function clearOfflineCopies(): Promise<void> {
  await invoke('clear_offline_snapshots').catch(() => undefined);
}

/** Run `refresh` (and the QuickBooks sync) once each time the connection returns. */
export function onReconnect(refresh: () => void): () => void {
  const handler = () => {
    refresh();
    invoke('trigger_sync').catch(() => undefined);
  };
  window.addEventListener('online', handler);
  return () => window.removeEventListener('online', handler);
}

/** "Offline — data as of 21 Dec, 08:00" for the banner. */
export function offlineBannerText(asOf: string, now: Date = new Date()): string {
  const when = new Date(asOf);
  if (Number.isNaN(when.getTime())) return 'Offline — showing saved data (time unknown). Read-only.';
  const minutes = Math.max(0, Math.round((now.getTime() - when.getTime()) / 60000));
  const age = minutes < 1 ? 'just now'
    : minutes < 60 ? `${minutes} min ago`
      : minutes < 48 * 60 ? `${Math.round(minutes / 60)} h ago`
        : `${Math.round(minutes / 1440)} days ago`;
  return `Offline — data as of ${when.toLocaleString()} (${age}). Read-only: approvals and changes are paused until you reconnect.`;
}
