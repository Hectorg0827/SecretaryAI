import { Link } from 'react-router-dom';
import { formatCurrency, formatNumber, tl, useT } from '../../lib/i18n';
import type { Goal, GoalProgress } from './modules/goals-watch';

export type PeriodGoal = Goal & { period_start?: string | null; metric?: string | null; target_value?: string | number | null; currency?: string; confirmed_at?: string | null; progress: (GoalProgress & { window?: { start: string; end: string }; source?: string; currency?: string; quality?: { lines_skipped?: number }; }) | null };
const iso = (year: number, month: number, day: number) => {
  const d = new Date(year, month, day);
  return [d.getFullYear(), String(d.getMonth() + 1).padStart(2, '0'), String(d.getDate()).padStart(2, '0')].join('-');
};
export function goalPeriods(today = new Date()) {
  const y = today.getFullYear(), q = Math.floor(today.getMonth() / 3);
  return [
    { key: 'ytd', label: tl('YTD sales goal', 'Meta anual de ventas'), start: iso(y, 0, 1), deadline: iso(y, 11, 31) },
    { key: 'qtd', label: tl('Q' + (q + 1) + ' sales goal', 'Meta de ventas T' + (q + 1)), start: iso(y, q * 3, 1), deadline: iso(y, q * 3 + 3, 0) },
  ];
}
export function matchingGoals(goals: PeriodGoal[], period: { start: string; deadline: string }) {
  return goals.filter(g => ['active', 'achieved', 'missed'].includes(g.status) && g.goal_type === 'sales_target'
    && Boolean(g.confirmed_at) && g.metric === 'net_sales' && g.period_start === period.start && g.deadline === period.deadline
    && Array.isArray(g.brands) && !g.brands.length && Array.isArray(g.states) && !g.states.length);
}
/** Parse and subtract decimal minor units exactly; reject unsafe or malformed input. */
export function goalCents(value: unknown): number | null {
  if (typeof value !== 'number' && typeof value !== 'string') return null;
  const m = /^(-?)(\d+)(?:\.(\d{1,2}))?$/.exec(String(value));
  if (!m) return null;
  const c = Number(m[2]) * 100 + Number((m[3] ?? '').padEnd(2, '0'));
  return Number.isSafeInteger(c) ? (m[1] ? -c : c) : null;
}
export function goalAmounts(g: PeriodGoal, period: { start: string; deadline: string }, today: string) {
  const target = goalCents(g.target_value);
  const p = g.progress;
  const actual = p && p.state !== 'unavailable' && p.source === 'quickbooks' && p.quality?.lines_skipped === 0
    && p.metric === 'net_sales' && p.currency === g.currency && p.window?.start === period.start
    && p.window?.end === today && goalCents(p.target) === target && p.as_of && Number.isFinite(Date.parse(p.as_of))
    ? goalCents(p.actual) : null;
  const gap = actual !== null && target !== null ? target - actual : null;
  return { target: target !== null && target > 0 ? target : null, actual,
    remaining: gap !== null && Number.isSafeInteger(gap) ? Math.max(0, gap) : null,
    percent: actual !== null && target !== null && target > 0 ? actual / target * 100 : null };
}
export function GoalScorecard({ goals, loading }: { goals: PeriodGoal[] | null; loading: boolean }) {
  const { lang } = useT();
  const now = new Date();
  const today = iso(now.getFullYear(), now.getMonth(), now.getDate());
  return <section className="grid gap-3 sm:grid-cols-2" aria-label={tl('Sales goals', 'Metas de ventas')}>
    {goalPeriods(now).map(period => {
      const matches = matchingGoals(goals ?? [], period);
      const goal = matches.length === 1 ? matches[0] : null;
      const a = goal ? goalAmounts(goal, period, today) : null;
      const money = (n: number | null | undefined) => n == null || !goal?.currency || !/^[A-Z]{3}$/.test(goal.currency) ? '—' : formatCurrency(lang, n / 100, goal.currency, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
      return <article key={period.key} className="min-w-0 rounded-xl border border-slate-200 bg-white p-4">
        <div className="flex flex-wrap items-center justify-between gap-2"><h2 className="font-semibold text-slate-900">{period.label}</h2><Link to="/insights/goals-and-watch" className="text-xs font-medium text-blue-700">{tl('Manage goals', 'Gestionar metas')}</Link></div>
        <p className="mt-1 text-xs text-slate-600">{period.start} – {period.deadline}</p>
        {loading ? <p role="status" className="mt-3 text-sm text-slate-600">{tl('Loading goals…', 'Cargando metas…')}</p> : !goals ? <p className="mt-3 text-sm text-slate-600">{tl('Goal data unavailable.', 'Datos de metas no disponibles.')}</p> : !goal ? <p className="mt-3 text-sm text-slate-600">{matches.length > 1 ? tl('Multiple matching targets; resolve in Goals & watch.', 'Hay varias metas; resuélvelas en Metas.') : tl('No confirmed company-wide target for this period. Set a goal.', 'Sin meta confirmada para este período. Define una meta.')}</p> : <>
          <dl className="mt-4 grid grid-cols-3 gap-2">
            {[[tl('Target', 'Meta'), money(a?.target)], [tl('Actual', 'Real'), money(a?.actual)], [tl('Remaining', 'Faltante'), money(a?.remaining)]].map(([label, value]) => <div key={label} className="min-w-0"><dt className="text-xs text-slate-600">{label}</dt><dd className="break-words font-semibold tabular-nums text-slate-900">{value}</dd></div>)}
          </dl>
          {a?.percent != null ? <><div className="mt-3 h-2 overflow-hidden rounded-full bg-slate-100" role="progressbar" aria-label={period.label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.max(0, Math.min(100, a.percent))}><div className={a.percent >= 100 ? 'h-full bg-emerald-600' : 'h-full bg-blue-700'} style={{ width: Math.max(0, Math.min(100, a.percent)) + '%' }} /></div><p className="mt-1 text-xs text-slate-600">{formatNumber(lang, a.percent, { maximumFractionDigits: 1 })}% {tl('attained', 'alcanzado')} · {tl('As of', 'Al')} {goal.progress?.as_of?.slice(0,10)}</p></> : <p className="mt-3 text-xs text-slate-600">{tl('Actual unavailable or incomplete; gap not calculated.', 'Datos reales no disponibles o incompletos; no se calcula el faltante.')}</p>}
          <Link className="mt-2 inline-block text-xs text-blue-700" to={'/insights/sales-report?period=' + period.key}>{tl('View sales detail', 'Ver detalle de ventas')}</Link>
        </>}
      </article>;
    })}
  </section>;
}
