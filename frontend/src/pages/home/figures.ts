/**
 * The figures behind the Owner, Sales rep and Finance Homes.
 *
 * Each figure loads and fails on its own, so one slow or broken source never
 * empties the page. An answer with an unexpected shape counts as "could not be
 * read": it must never turn into a zero.
 */
import { localIsoDate } from '../../lib/localDate';
import { readDeviceCopy, writeDeviceCopy } from '../../lib/deviceCopy';
import { useCallback, useEffect, useState } from 'react';
import { api } from '../../lib/api';
import type { Role } from '../../hooks/useAuth';
import { isQuickBooksNotConnected } from '../../lib/quickbooks';

export type HomeKind = 'owner' | 'rep' | 'finance';

/** Which roles have a Home built around their figures. The server checks every figure again. */
export function homeKind(role: Role): HomeKind | null {
  if (role === 'owner' || role === 'manager') return 'owner';
  if (role === 'sales_rep') return 'rep';
  if (role === 'finance_controller' || role === 'ar_specialist' || role === 'ap_specialist') return 'finance';
  return null;
}

export interface Mover { id: string; name: string; change: string }
export interface MonthSales {
  start: string; end: string; sales: string; last_year: string; change_pct: string | null; movers: Mover[]; read_at: string;
}
export interface GoalPace {
  id: string; title: string; end: string; currency: string; target: string; sold: string; left: string; days_left: number;
  at_this_pace: string | null; needed_a_day: string; average_a_day: string | null;
}
export type CompanySales = MonthSales & { goal: GoalPace | null; goal_status: 'observed' | 'unavailable' };
export interface LateCustomer { id: string; name: string; last_order: string; days_since: number; usual_days: number; order_days: number }
export type MyCustomers = { state: 'no_customers'; read_at: string } | (MonthSales & {
  state: 'observed'; customers: number; customers_ordered: number; late_count: number; late: LateCustomer[];
  /** Up or down against the rep's own goal; null when no goal is set. */
  pace?: RepPace | null;
});
export interface RepPace { unit: 'cases' | 'dollars'; goal: string; sold: string; expected: string; gap: string; to_go: string; days_left: number }
/** How many customers, never who or how much. */
export interface MyPayments { due_soon: number; past_due: number; read_at: string }
type Money<T> = { state: 'currency_needed'; read_at: string } | ({ state: 'observed'; currency: string; read_at: string } & T);
export type Bucket = 'days_1_30' | 'days_31_60' | 'days_61_90' | 'days_91_plus';
export type Receivables = Money<{
  past_due: string; over_60: string; buckets: Record<Bucket, string>; customers_late: number; left_out: number;
  first: { customer_id: string; name: string; past_due: string; over_60: string; invoices: number; credit_to_apply: boolean }[];
}>;
export type Payables = Money<{
  due_this_week: string; due_this_week_count: number; late: string; late_count: number; left_out: number;
  first: { bill_id: string; name: string; due_date: string | null; balance: string; days_late: number }[];
}>;
export type Cash = Money<{
  in_bank: string; lowest: string; lowest_week_start: string; weeks: number; threshold: string | null;
  below_threshold: boolean; doubtful_left_out: string; partial: boolean; orders_missing: boolean;
}>;
export type Margin = Money<{ margin_pct: string | null; cost_coverage_pct: string | null }>;

export interface Figures {
  sales: CompanySales; 'my-customers': MyCustomers; 'my-payments': MyPayments;
  receivables: Receivables; payables: Payables; cash: Cash; margin: Margin;
}
export type FigureName = keyof Figures;
/** `hidden`: the company's plan does not include it. */
export type Figure<T> = { status: 'loading' | 'error' | 'no_quickbooks' | 'hidden' } | {
  status: 'ready'; data: T;
  /** An earlier answer: being replaced, or the new one could not be read. */
  earlier?: 'updating' | 'failed';
};
export type FigureSet = { [K in FigureName]?: Figure<Figures[K]> };

const amount = (value: unknown) => typeof value === 'string' && /^-?\d+(\.\d+)?$/.test(value);
const list = Array.isArray;
const month = (d: any) => amount(d.sales) && amount(d.last_year) && list(d.movers) && typeof d.start === 'string';
const VALID: Record<FigureName, (d: any) => boolean> = {
  sales: (d) => month(d) && (d.goal === null || amount(d.goal?.target)),
  'my-customers': (d) => d.state === 'no_customers' || (month(d) && list(d.late) && Number.isInteger(d.customers)
    && (d.pace == null || (amount(d.pace.gap) && amount(d.pace.sold) && amount(d.pace.to_go) && Number(d.pace.goal) > 0))),
  'my-payments': (d) => Number.isInteger(d.due_soon) && Number.isInteger(d.past_due),
  receivables: (d) => amount(d.past_due) && amount(d.over_60) && list(d.first) && amount(d.buckets?.days_1_30),
  payables: (d) => amount(d.due_this_week) && amount(d.late) && list(d.first),
  cash: (d) => amount(d.in_bank) && amount(d.lowest) && typeof d.lowest_week_start === 'string',
  margin: (d) => d.margin_pct === null || amount(d.margin_pct),
};
export function isValid(name: FigureName, data: unknown): boolean {
  if (!data || typeof data !== 'object') return false;
  if ((data as { state?: unknown }).state === 'currency_needed') return name !== 'sales' && name !== 'my-customers' && name !== 'my-payments';
  return VALID[name](data);
}

/** Read two at a time: these all come from QuickBooks, which limits how fast it answers. */
const LANES: Partial<Record<Role, FigureName[][]>> = {
  owner: [['sales', 'margin'], ['receivables', 'cash']],
  manager: [['sales', 'margin'], ['receivables', 'cash']],
  sales_rep: [['my-customers'], ['my-payments']],
  finance_controller: [['receivables', 'payables'], ['cash']],
  ar_specialist: [['receivables']],
  ap_specialist: [['payables']],
};

/** What stays on a rep's phone: totals and counts, never which customers. */
const withoutNames = (data: object) => ({ ...data, ...('movers' in data ? { movers: [] } : {}), ...('late' in data ? { late: [] } : {}) });

/** Not allowed to see it, or not any more: an earlier answer must go too. */
const refused = (error: unknown) => [401, 402, 403].includes((error as { status?: number } | null)?.status ?? 0);

export const localToday = (now = new Date()): string => localIsoDate(now);

export function useFigures(role: Role): { figures: FigureSet; reload: () => void } {
  const [figures, setFigures] = useState<FigureSet>({});
  const [round, setRound] = useState(0);
  useEffect(() => {
    let active = true;
    const lanes = LANES[role] ?? [];
    const names = lanes.flat();
    const kept = (name: FigureName): unknown => (name === 'my-customers' || name === 'my-payments' ? readDeviceCopy(name) : null);
    setFigures(Object.fromEntries(names.map((name) => {
      const data = kept(name);
      return [name, isValid(name, data) ? { status: 'ready', data, earlier: 'updating' } : { status: 'loading' }];
    })) as FigureSet);
    const dated = (name: FigureName) => (name === 'sales' || name === 'my-customers' || name === 'my-payments' ? `?today=${localToday()}` : '');
    // The server's last answer comes at once. It never replaces a new one.
    const waitingFor = (figure?: Figure<unknown>) => figure?.status === 'loading' || (figure?.status === 'ready' && figure.earlier === 'updating');
    const earlier = async (name: FigureName) => {
      try {
        const query = dated(name);
        const data = await api.get<unknown>(`/api/home/${name}${query}${query ? '&' : '?'}last=true`);
        if (active && isValid(name, data)) setFigures((old) => (waitingFor(old[name]) ? { ...old, [name]: { status: 'ready', data, earlier: 'updating' } } as FigureSet : old));
      } catch { /* None kept: wait for the new one. */ }
    };
    for (const name of names) void earlier(name);
    const read = async (name: FigureName) => {
      let next: Figure<unknown>;
      let lost = false; // no answer, as opposed to a refusal
      try {
        const data = await api.get<unknown>(`/api/home/${name}${dated(name)}`);
        next = isValid(name, data) ? { status: 'ready', data } : { status: 'error' };
        if (next.status === 'ready' && (name === 'my-customers' || name === 'my-payments')) writeDeviceCopy(name, withoutNames(data as object));
      } catch (error) {
        const code = (error as { code?: unknown } | null)?.code;
        next = { status: isQuickBooksNotConnected(error) ? 'no_quickbooks'
          : code === 'plan_upgrade_required' ? 'hidden' : 'error' };
        if (next.status === 'error' && !refused(error)) lost = true;
      }
      if (active) setFigures((old) => {
        const shown = old[name];
        return { ...old, [name]: lost && shown?.status === 'ready' ? { ...shown, earlier: 'failed' } : next } as FigureSet;
      });
    };
    for (const lane of lanes) {
      void (async () => { for (const name of lane) if (active) await read(name); })();
    }
    return () => { active = false; };
  }, [role, round]);
  return { figures, reload: useCallback(() => setRound((n) => n + 1), []) };
}

export const ready = <T,>(figure: Figure<T> | undefined): T | null => (figure?.status === 'ready' ? figure.data : null);
/** The amounts, or null while loading, broken, or before the currency is chosen. */
export function money<T>(figure: Figure<Money<T>> | undefined): ({ currency: string } & T) | null {
  const data = ready(figure);
  return data && data.state === 'observed' ? data as { currency: string } & T : null;
}
