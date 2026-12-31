/**
 * Session-scoped Stale-While-Revalidate (SWR) view cache for instant tab switches.
 *
 * Security & test isolation rules:
 * - Never caches or returns data when `secretary_token` is absent (signed out or unit tests).
 * - Binds every entry to a localStorage epoch + company + role + session token, so
 *   `localStorage.clear()`, sign-out, token rotation, or tenant/role changes immediately
 *   invalidate prior entries with zero cross-user or cross-test leakage.
 */

const EPOCH_KEY = 'lionbi_view_cache_epoch';
const DEFAULT_TTL_MS = 180_000; // 3 minutes

type CacheEntry<T> = {
  scope: string;
  expiresAt: number;
  value: T;
};

const store = new Map<string, CacheEntry<unknown>>();

function activeScope(): string | null {
  if (typeof localStorage === 'undefined') return null;
  let token: string | null = null;
  try {
    token = localStorage.getItem('secretary_token');
  } catch {
    return null;
  }
  if (!token) {
    store.clear();
    return null;
  }
  let epoch: string | null = null;
  try {
    epoch = localStorage.getItem(EPOCH_KEY);
    if (!epoch) {
      epoch = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
      localStorage.setItem(EPOCH_KEY, epoch);
    }
    const company = localStorage.getItem('secretary_company_id') ?? '';
    const role = localStorage.getItem('secretary_role') ?? '';
    return `${epoch}|${company}|${role}|${token}`;
  } catch {
    return null;
  }
}

function pruneOtherScopes(currentScope: string): void {
  for (const [key, entry] of store.entries()) {
    if (entry.scope !== currentScope || entry.expiresAt <= Date.now()) {
      store.delete(key);
    }
  }
}

export function readViewCache<T>(key: string): T | null {
  const scope = activeScope();
  if (!scope) return null;
  pruneOtherScopes(scope);
  const hit = store.get(key);
  if (!hit || hit.scope !== scope || hit.expiresAt <= Date.now()) {
    store.delete(key);
    return null;
  }
  return hit.value as T;
}

export function writeViewCache<T>(key: string, value: T, ttlMs = DEFAULT_TTL_MS): void {
  const scope = activeScope();
  if (!scope) return;
  pruneOtherScopes(scope);
  store.set(key, {
    scope,
    expiresAt: Date.now() + ttlMs,
    value,
  });
}

export function clearViewCache(key?: string): void {
  if (key) {
    store.delete(key);
  } else {
    store.clear();
  }
}
