import { useEffect, useState } from 'react';
import { ArrowRight, RefreshCw } from 'lucide-react';
import { api } from '../../lib/api';
import { currentLang, localeFor, tl, useT } from '../../lib/i18n';

type Unit = 'cases' | 'dollars';
type Goal = { unit: Unit; target: number; actual: string | null; remaining: string | null; percent: number | null };
type Coverage = { assigned: number; ordered: number; sales: string };
type Rep = Coverage & { id: string; name: string; goal: Goal | null; cases: string | null; gap: string | null; late: number };
type Team = Coverage & { through: string; source_system: string; source_observed_at: string;
  currency: string | null; quantity_unit: 'cases'; accounting_reconciled: boolean; goals: (Goal & { reps: number })[]; rows: Rep[] };

function display(value: number | string | null, unit: Unit = 'cases', currency?: string | null) {
  if (value === null) return '—';
  const locale = localeFor(currentLang());
  if (typeof value === 'number' && unit === 'cases') return value.toLocaleString(locale, { maximumFractionDigits: 2 });
  const match = /^(-?)(\d+)(?:\.(\d{1,2}))?$/.exec(String(value));
  if (!match) return '—';
  const [, sign, whole, fraction = ''] = match;
  const money = unit === 'dollars';
  const digits = money ? fraction.padEnd(2, '0') : fraction.replace(/0+$/, '');
  const formatter = new Intl.NumberFormat(locale, {
    ...(money && currency ? { style: 'currency', currency } : {}),
    minimumFractionDigits: digits.length, maximumFractionDigits: digits.length,
  });
  // Keep even the integer portion exact and preserve the sign of sub-dollar amounts.
  const integer = sign && BigInt(whole) === 0n ? -0 : BigInt(sign + whole);
  return formatter.formatToParts(integer).map(part => part.type === 'fraction' ? digits : part.value).join('');
}

function negative(value: string | null) {
  return !!value?.startsWith('-') && /[1-9]/.test(value);
}

function Progress({ goal, currency }: { goal: Goal; currency: string | null }) {
  const fmt = (n: number | string | null) => display(n, goal.unit, currency);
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
      : /^0+(\.0+)?$/.test(goal.remaining) ? tl('Goal reached', 'Meta alcanzada')
      : tl(fmt(goal.remaining) + ' remaining', 'Faltan ' + fmt(goal.remaining))}</p>
  </div>;
}

function coaching(r: Rep, currency: string | null) {
  if (!r.assigned) return tl('Assign customers', 'Asignar clientes');
  if (!r.goal) return tl('Set a monthly goal', 'Definir meta mensual');
  if (r.gap === null) return tl('Check product quantities', 'Verificar cantidades');
  if (negative(r.gap)) {
    const gap = display(r.gap.slice(1), r.goal.unit, currency);
    return tl(gap + ' behind pace', 'Faltan ' + gap + ' para ir al día');
  }
  return '';
}

export function TeamPerformance({ openRep }: { openRep: (id: string) => void }) {
  useT();
  const [data, set] = useState<Team>();
  const [failed, fail] = useState<false | 'connect' | 'error'>(false);
  const [refresh, reload] = useState(0);
  useEffect(() => {
    let active = true;
    set(undefined); fail(false);
    api.get<Team>('/api/field/team-performance').then(d => { if (active) set(d); })
      .catch(error => { if (active) fail(error?.code === 'quickbooks_not_connected' ? 'connect' : 'error'); });
    return () => { active = false; };
  }, [refresh]);
  const button = <button className="inline-flex min-h-11 items-center gap-2 rounded-lg px-3 font-semibold text-blue-700 hover:bg-blue-50"
    onClick={() => reload(x => x + 1)}><RefreshCw size={16} />{tl('Refresh', 'Actualizar')}</button>;
  if (failed === 'connect') return <div role="alert">{tl('Ask the owner to connect QuickBooks in Settings → Integrations.',
    'Pide al propietario que conecte QuickBooks en Configuración → Integraciones.')} {button}</div>;
  if (failed) return <div role="alert">{tl('Team results unavailable.', 'Resultados del equipo no disponibles.')} {button}</div>;
  if (!data) return <p role="status">{tl('Reading team sales…', 'Consultando ventas del equipo…')}</p>;
  const rows = [...data.rows].sort((a,b) => Number(!!coaching(b, data.currency)) - Number(!!coaching(a, data.currency)) || b.late - a.late);
  const behind = rows.filter(r => negative(r.gap) && r.assigned).length;
  const date = new Date(data.through + 'T12:00:00Z').toLocaleDateString(localeFor(currentLang()), { dateStyle: 'medium', timeZone: 'UTC' });
  return <section className="space-y-4">
    <div className="flex flex-wrap items-center justify-between">
      <h2 className="text-lg font-bold">{tl('Month to date through ', 'Mes en curso hasta el ')}{date}</h2>{button}
    </div>
    <p className="text-xs text-slate-600">
      {data.source_system === 'quickbooks_online' ? 'QuickBooks Online' : data.source_system === 'quickbooks_desktop' ? 'QuickBooks Desktop' : 'QuickBooks'}
      {' · '}{data.currency || tl('Currency unconfirmed', 'Moneda sin confirmar')}
      {' · '}{tl('Cases', 'Cajas')}
      {' · '}{data.source_observed_at ? tl('Read ', 'Consulta ') + new Date(data.source_observed_at).toLocaleString(localeFor(currentLang())) : tl('Read time unknown', 'Hora desconocida')}
      {' · '}{data.accounting_reconciled ? tl('Reconciled', 'Conciliado') : tl('Pending accounting reconciliation', 'Pendiente de conciliación contable')}
    </p>
    <div className="grid grid-cols-2 gap-3 rounded-2xl border border-slate-200 bg-white p-4 sm:grid-cols-3">
      {[[tl('Net sales', 'Ventas netas'), display(data.sales, 'dollars', data.currency)],
        [tl('Customers ordering', 'Clientes con pedidos'), data.ordered + ' / ' + data.assigned],
        [tl('Reps behind pace', 'Vendedores atrasados'), behind]].map(([label, value]) =>
        <div key={label} className="min-w-0"><div className="text-xs text-slate-600">{label}</div>
          <strong className="break-words text-xl tabular-nums">{value}</strong></div>)}
    </div>
    <div className="grid gap-3 sm:grid-cols-2">
      {data.goals.map(g => <div key={g.unit} className="rounded-xl border border-slate-200 bg-white p-4">
        <h3 className="mb-2 font-semibold">{g.unit === 'cases' ? tl('Case goal', 'Meta de cajas') : tl('Dollar goal', 'Meta en dólares')}
          <span className="ml-2 text-xs font-normal text-slate-600">{tl('Reps', 'Vendedores')} · {g.reps}</span></h3>
        <Progress currency={data.currency} goal={g} />
      </div>)}
    </div>
    <p className="text-xs text-slate-600">{tl('Each goal includes only reps with that target type. Cases use QuickBooks quantities. Pace counts completed weekdays.',
      'Cada meta incluye solo vendedores con ese tipo de meta. Las cajas usan cantidades de QuickBooks. El ritmo cuenta los días de lunes a viernes ya transcurridos.')}</p>
    <h3 className="font-bold">{tl('Rep performance', 'Desempeño por vendedor')}</h3>
    <ul className="divide-y divide-slate-200 rounded-2xl border border-slate-200 bg-white">
      {rows.map(r => <li key={r.id} className="grid items-center gap-3 p-4 md:grid-cols-3">
        <div><h4 className="break-words font-bold">{r.name}</h4>
          <p>{display(r.sales, 'dollars', data.currency)} · {display(r.cases)} {tl('cases', 'cajas')}</p>
          <p className="text-xs text-slate-600">{r.ordered} / {r.assigned} {tl('customers ordered', 'clientes con pedidos')}</p></div>
        {r.goal ? <div><p className="text-xs font-semibold">{r.goal.unit === 'cases' ? tl('Cases', 'Cajas') : tl('Dollars', 'Dólares')}</p>
          <Progress currency={data.currency} goal={r.goal}/></div> : <p>{tl('No goal set', 'Sin meta')}</p>}
        <div className="md:text-right">
          {coaching(r, data.currency) && <strong className="text-amber-800">{coaching(r, data.currency)}</strong>}
          {r.late > 0 && <p>{r.late} {tl('late to reorder', 'con retraso en su pedido')}</p>}
          {r.assigned > 0 && <button className="inline-flex min-h-11 items-center gap-1 font-semibold text-blue-700"
            onClick={() => openRep(r.id)}>{tl('View customers', 'Ver clientes')}<ArrowRight size={16}/></button>}
        </div>
      </li>)}
    </ul>
  </section>;
}
