/**
 * What a sales rep sees first, kept on their own phone for the day.
 *
 * Only three things: their sales card, how many payments are due, and today's
 * route (the stops they picked). Never the customer list, which customers are
 * late, invoices, prices or company finances. A copy
 * is used only by the same person, in the same company, on the same date, and
 * is erased on sign-out. Every failure reads as "nothing kept".
 */
import { localIsoDate } from './localDate';

const KEY = 'lionbi_rep_day';
export type DevicePart = 'my-customers' | 'my-payments' | 'route';
interface Copy { who: string; day: string; parts: Partial<Record<DevicePart, unknown>> }

/** The signed-in rep, or null for anyone else. */
function who(): string | null {
  try {
    const part = (localStorage.getItem('secretary_token') ?? '').split('.')[1];
    if (!part) return null;
    const claims = JSON.parse(atob(part.replace(/-/g, '+').replace(/_/g, '/'))) as { sub?: unknown; company_id?: unknown; role?: unknown };
    return claims.role === 'sales_rep' && claims.sub && claims.company_id ? `${String(claims.company_id)}|${String(claims.sub)}` : null;
  } catch { return null; }
}

function load(): Copy | null {
  try {
    const me = who();
    const raw = localStorage.getItem(KEY);
    if (!raw) return null;
    const copy = JSON.parse(raw) as Copy;
    if (me && copy.who === me && copy.day === localIsoDate(new Date()) && copy.parts && typeof copy.parts === 'object') return copy;
    localStorage.removeItem(KEY); // another person or another day
  } catch { clearDeviceCopy(); }
  return null;
}

export function readDeviceCopy<T>(part: DevicePart): T | null {
  return (load()?.parts[part] as T | undefined) ?? null;
}

export function writeDeviceCopy(part: DevicePart, value: unknown): void {
  const me = who();
  if (!me) return;
  try {
    localStorage.setItem(KEY, JSON.stringify({ who: me, day: localIsoDate(new Date()), parts: { ...load()?.parts, [part]: value } } satisfies Copy));
  } catch { /* Private window or full storage: only costs speed. */ }
}

export function clearDeviceCopy(): void {
  try { localStorage.removeItem(KEY); } catch { /* nothing kept */ }
}
