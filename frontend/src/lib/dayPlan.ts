/** Plan my day: types, calls and the simple geometry behind "who is close". No AI is used. */
import { api } from './api';
import { localIsoDate } from './localDate';

export interface PlanAccount {
  id: string; name: string; city: string; zip: string; point: [number, number] | null; score: number; license_linked: boolean;
  past_due: { amount: string; days: number } | null;
  due_soon: { amount: string; days: number } | null;
  late: { days_since: number; usual_days: number } | null;
  follow_up: { id: string; text: string; date: string } | null;
  last_note: { text: string; date: string } | null;
  ideas: { item_id: string; name: string; stores: number }[];
}
export interface PlanProspect { state: string; permit: string; name: string; street: string; city: string; zip: string; license_type: string; miles: number }
export type SavedStop =
  | { type: 'account'; id: string; name: string; follow_up: string; offer: string; done: boolean }
  | { type: 'prospect'; id: string; name: string; address: string; license_type: string; done: boolean };

export const NEAR_MILES = 2;
export const BEST = 5;

export const dayPlan = {
  choices: () => api.get<{ prospecting_enabled?: boolean; accounts: PlanAccount[]; complete: boolean }>(`/api/field/plan?today=${localIsoDate(new Date())}`),
  today: () => api.get<{ stops: SavedStop[] | null }>(`/api/field/plan/today?today=${localIsoDate(new Date())}`),
  save: (stops: SavedStop[]) => api.put<{ saved: boolean }>('/api/field/plan', { date: localIsoDate(new Date()), stops }),
  prospects: ([lat, lon]: [number, number]) =>
    api.get<{ items: PlanProspect[] }>(`/api/field/prospects?lat=${lat.toFixed(3)}&lon=${lon.toFixed(3)}&radius=${NEAR_MILES}`),
};

/** Straight-line miles. */
export function miles(a: [number, number], b: [number, number]): number {
  const rad = (n: number) => (n * Math.PI) / 180;
  const h = Math.sin(rad(b[0] - a[0]) / 2) ** 2 + Math.cos(rad(a[0])) * Math.cos(rad(b[0])) * Math.sin(rad(b[1] - a[1]) / 2) ** 2;
  return 7917.5 * Math.asin(Math.sqrt(Math.min(1, h)));
}

const byNeed = (a: PlanAccount, b: PlanAccount) => b.score - a.score || a.name.localeCompare(b.name);

/** Start with the first stop picked, then always the closest next one. A stop without a location follows its own ZIP. */
export function orderRoute(picked: PlanAccount[]): PlanAccount[] {
  const left = [...picked];
  const out: PlanAccount[] = [];
  while (left.length) {
    const from = out[out.length - 1];
    const far = (c: PlanAccount) => (!from ? 0 : c.zip && c.zip === from.zip && !(c.point && from.point) ? 0.5
      : c.point && from.point ? miles(from.point, c.point) : Infinity);
    let next = 0;
    if (from) left.forEach((c, i) => { if (far(c) < far(left[next])) next = i; });
    out.push(...left.splice(next, 1));
  }
  return out;
}

export interface Near { account: PlanAccount; to: PlanAccount | null; miles: number | null }

/** Nobody picked yet: who needs a visit most. Otherwise: who is close to a stop, weighing need against distance. */
export function suggest(accounts: PlanAccount[], picked: PlanAccount[], limit = 3): Near[] {
  const rest = accounts.filter((a) => !picked.includes(a));
  if (!picked.length) return [...rest].sort(byNeed).slice(0, limit).map((account) => ({ account, to: null, miles: null }));
  const near: Near[] = [];
  for (const account of rest) {
    let best: Near | null = null;
    for (const to of picked) {
      const d = account.point && to.point ? miles(account.point, to.point) : null;
      if (d !== null ? d <= NEAR_MILES : Boolean(account.zip) && account.zip === to.zip) {
        if (!best || (d !== null && (best.miles === null || d < best.miles))) best = { account, to, miles: d };
      }
    }
    if (best) near.push(best);
  }
  const worth = (n: Near) => n.account.score - (n.miles ?? 1) * 0.8;
  return near.sort((a, b) => worth(b) - worth(a) || byNeed(a.account, b.account)).slice(0, limit);
}

/** The customer who needs a visit most, then the best ones close by, then the next in need. */
export function pickBest(accounts: PlanAccount[], count = BEST): PlanAccount[] {
  const out: PlanAccount[] = [];
  const need = [...accounts].filter((a) => a.score > 0).sort(byNeed);
  while (out.length < count) {
    const next = (out.length ? suggest(need, out, 1)[0]?.account : undefined) ?? need.find((a) => !out.includes(a));
    if (!next) break;
    out.push(next);
  }
  return out;
}
