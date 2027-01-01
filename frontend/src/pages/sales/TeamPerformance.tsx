import { useEffect, useState } from 'react';
import { ArrowRight, RefreshCw } from 'lucide-react';
import { api } from '../../lib/api';
import { currentLang, localeFor, tl, useT } from '../../lib/i18n';

type Unit = 'cases' | 'dollars';
type Goal = { unit: Unit; target: number; actual: string | null; remaining: string | null; percent: number | null };
type Coverage = { assigned: number; ordered: number; sales: string };
type Rep = Coverage & { id: string; name: string; goal: Goal | null; cases: string | null; gap: string | null; late: number };
type Team = Coverage & { through: string; goals: (Goal & { reps: number })[]; rows: Rep[] };

function display(value: number | string | null, unit: Unit = 'cases') {
  if (value === null) return '—';
  return Number(value).toLocaleString(localeFor(currentLang()), unit === 'cases'
    ? { maximumFractionDigits: 2 } : { style: 'currency', currency: 'USD' });
}

function Progress({ goal }: { goal: Goal }) {
  const fmt = (n: number | string | null) => display(n, goal.unit);
  return <div className="space-y-2 tabular-nums">
    <div className="flex flex-wrap items-baseline justify-between gap-1">
      <span><strong className="text-lg">{fmt(goal.actual)}</strong> / {fmt(goal.target)}</span>
      <b>{goal.percent === null ? '—' : display(goal.percent) + '%'}</b>
    </div>
    <div className="h-2 overflow-hidden rounded-full bg-slate-100" aria-hidden="true">
      {goal.percent !== null && <div className={goal.percent >= 100 ? 'h-full bg-emerald-600' : 'h-full bg-blue-600'}
        style={{ width: Math.max(0, Math.min(100, goal.percent)) + '%' }} />}
    </div>
    <p className="text-xs text-slate-600">{goal.remaining === null ? tl('Quantity unavailable', 'Cantidad no disponible')
      : Number(goal.remaining) === 0 ? tl('Goal reached', 'Meta alcanzada')
      : tl(fmt(goal.remaining) + ' remaining', 'Faltan ' + fmt(goal.remaining))}</p>
  </div>;
}

function coaching(r: Rep) {
  if (!r.assigned) return tl('Assign customers', 'Asignar clientes');
  if (!r.goal) return tl('Set a monthly goal', 'Definir meta mensual');
  if (r.gap === null) return tl('Check product quantities', 'Verificar cantidades');
  if (Number(r.gap) < 0) {
    const gap = display(-Number(r.gap), r.goal.unit);
    return tl(gap + ' behind pace', 'Faltan ' + gap + ' para ir al día');
  }
  return '';
}

export function TeamPerformance({ openRep }: { openRep: (id: string) => void }) {
  useT();
  const [data, set] = useState<Team>();
  const [failed, fail] = useState(false);
  const [refresh, reload] = useState(0);
  useEffect(() => {
    let active = true;
    set(undefined); fail(false);
    api.get<Team>('/api/field/team-performance').then(d => { if (active) set(d); })
      .catch(() => { if (active) fail(true); });
    return () => { active = false; };
  }, [refresh]);
  const button = <button className="inline-flex min-h-11 items-center gap-2 rounded-lg px-3 font-semibold text-blue-700 hover:bg-blue-50"
    onClick={() => reload(x => x + 1)}><RefreshCw size={16} />{tl('Refresh', 'Actualizar')}</button>;
  if (failed) return <div role="alert">{tl('Team results unavailable.', 'Resultados del equipo no disponibles.')} {button}</div>;
  if (!data) return <p role="status">{tl('Reading team sales…', 'Consultando ventas del equipo…')}</p>;
  const rows = [...data.rows].sort((a,b) => Number(!!coaching(b)) - Number(!!coaching(a)) || b.late - a.late);
  const behind = rows.filter(r => Number(r.gap) < 0 && r.assigned).length;
  const date = new Date(data.through + 'T12:00:00Z').toLocaleDateString(localeFor(currentLang()), { dateStyle: 'medium', timeZone: 'UTC' });
  return <section className="space-y-4">
    <div className="flex flex-wrap items-center justify-between">
      <h2 className="text-lg font-bold">{tl('Month to date through ', 'Mes en curso hasta el ')}{date}</h2>{button}
    </div>
    <div className="grid grid-cols-2 gap-3 rounded-2xl border border-slate-200 bg-white p-4 sm:grid-cols-3">
      {[[tl('Net sales', 'Ventas netas'), display(data.sales,'dollars')],
        [tl('Customers ordering', 'Clientes con pedidos'), data.ordered + ' / ' + data.assigned],
        [tl('Reps behind pace', 'Vendedores atrasados'), behind]].map(([label, value]) =>
        <div key={label} className="min-w-0"><div className="text-xs text-slate-600">{label}</div>
          <strong className="break-words text-xl tabular-nums">{value}</strong></div>)}
    </div>
    <div className="grid gap-3 sm:grid-cols-2">
      {data.goals.map(g => <div key={g.unit} className="rounded-xl border border-slate-200 bg-white p-4">
        <h3 className="mb-2 font-semibold">{g.unit === 'cases' ? tl('Case goal', 'Meta de cajas') : tl('Dollar goal', 'Meta en dólares')}
          <span className="ml-2 text-xs font-normal text-slate-600">{tl('Reps', 'Vendedores')} · {g.reps}</span></h3>
        <Progress goal={g} />
      </div>)}
    </div>
    <p className="text-xs text-slate-600">{tl('Each goal includes only reps with that target type. Cases use QuickBooks quantities. Pace counts completed weekdays.',
      'Cada meta incluye solo vendedores con ese tipo de meta. Las cajas usan cantidades de QuickBooks. El ritmo cuenta los días de lunes a viernes ya transcurridos.')}</p>
    <h3 className="font-bold">{tl('Rep performance', 'Desempeño por vendedor')}</h3>
    <ul className="divide-y divide-slate-200 rounded-2xl border border-slate-200 bg-white">
      {rows.map(r => <li key={r.id} className="grid items-center gap-3 p-4 md:grid-cols-3">
        <div><h4 className="break-words font-bold">{r.name}</h4>
          <p>{display(r.sales,'dollars')} · {display(r.cases)} {tl('cases', 'cajas')}</p>
          <p className="text-xs text-slate-600">{r.ordered} / {r.assigned} {tl('customers ordered', 'clientes con pedidos')}</p></div>
        {r.goal ? <div><p className="text-xs font-semibold">{r.goal.unit === 'cases' ? tl('Cases', 'Cajas') : tl('Dollars', 'Dólares')}</p>
          <Progress goal={r.goal}/></div> : <p>{tl('No goal set', 'Sin meta')}</p>}
        <div className="md:text-right">
          {coaching(r) && <strong className="text-amber-800">{coaching(r)}</strong>}
          {r.late > 0 && <p>{r.late} {tl('late to reorder', 'con retraso en su pedido')}</p>}
          {r.assigned > 0 && <button className="inline-flex min-h-11 items-center gap-1 font-semibold text-blue-700"
            onClick={() => openRep(r.id)}>{tl('View customers', 'Ver clientes')}<ArrowRight size={16}/></button>}
        </div>
      </li>)}
    </ul>
  </section>;
}
