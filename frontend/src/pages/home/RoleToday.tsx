import { useEffect, useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import type { Role } from '../../hooks/useAuth';
import type { DashboardSummary } from '../../lib/api';
import { formatCurrency, formatDate, tl, useT, type Lang } from '../../lib/i18n';
import { salesOps, type Contest, type LeaderRow } from '../../lib/salesOps';
import { digLink } from '../../lib/dig';
import { moneyLink, type MoneyView } from '../../lib/money';
import { periodQuery, periodTitle, rangeOf, type Period } from '../../lib/period';
import { workspace, type TaskSummary } from '../../lib/workspace';
import { money, ready, type Bucket, type Figure, type FigureSet, type HomeKind, type LateCustomer, type Mover } from './figures';
import './role-today.css';

const whole = (lang: Lang, value: string, currency = 'USD') =>
  formatCurrency(lang, Number(value), currency, { maximumFractionDigits: 0 });
const day = (lang: Lang, value: string) => formatDate(lang, value, { month: 'long', day: 'numeric' });
const monthName = (lang: Lang, value: string) => {
  const name = formatDate(lang, value, { month: 'long' });
  return lang === 'es' ? name : name[0].toUpperCase() + name.slice(1);
};
const pct = (lang: Lang, value: string) => `${Math.abs(Number(value)).toLocaleString(lang === 'es' ? 'es-419' : 'en-US')}%`;

// ── headline: the one sentence worth reading ──────────────────────────────────

/** One sentence about a period other than this month. */
function periodHeadline(period: Period, figures: FigureSet, lang: Lang): { head: string; sub: string } | null {
  const name = periodTitle(period, lang);
  if (period.id === 'next_month') {
    const d = money(figures.ahead);
    if (!d) return null;
    const goal = d.goal;
    return {
      head: goal ? tl(`${goal.title}: ${whole(lang, goal.target, goal.currency)} by ${day(lang, goal.end)}.`, `${goal.title}: ${whole(lang, goal.target, goal.currency)} para el ${day(lang, goal.end)}.`)
        : tl(`${name} has not started.`, `${name} no ha empezado.`),
      sub: tl(`${name} last year: ${whole(lang, d.last_year, d.currency)} in sales.`, `${name} del año pasado: ${whole(lang, d.last_year, d.currency)} en ventas.`)
        + (goal ? '' : d.goal_status === 'unavailable' ? tl(' Your goals could not be read.', ' No se pudieron leer sus metas.')
          : tl(' No goal is set for it yet.', ' Aún no tiene una meta para ese mes.')) };
  }
  const sales = ready(figures.sales);
  if (!sales) return null;
  const change = sales.change_pct == null ? null : Number(sales.change_pct);
  const sub = tl(`The same dates a year earlier: ${whole(lang, sales.last_year)}.`, `Las mismas fechas un año antes: ${whole(lang, sales.last_year)}.`);
  const total = whole(lang, sales.sales);
  return { sub, head: !change ? tl(`${name}: ${total} in sales.`, `${name}: ${total} en ventas.`)
    : change > 0 ? tl(`${name}: ${total} in sales, up ${pct(lang, sales.change_pct!)} from a year earlier.`, `${name}: ${total} en ventas, ${pct(lang, sales.change_pct!)} más que un año antes.`)
      : tl(`${name}: ${total} in sales, down ${pct(lang, sales.change_pct!)} from a year earlier.`, `${name}: ${total} en ventas, ${pct(lang, sales.change_pct!)} menos que un año antes.`) };
}

export function headline(kind: HomeKind, role: Role, figures: FigureSet, lang: Lang, period?: Period): { head: string; sub: string } | null {
  if (kind === 'owner' && period && period.id !== 'mtd') return periodHeadline(period, figures, lang);
  if (kind === 'owner') {
    const sales = ready(figures.sales);
    if (!sales) return null;
    const { goal } = sales;
    const name = monthName(lang, sales.start);
    const change = sales.change_pct == null ? null : Number(sales.change_pct);
    const compared = tl(`The same dates last year: ${whole(lang, sales.last_year)}.`, `Las mismas fechas del año pasado: ${whole(lang, sales.last_year)}.`);
    if (goal) {
      const target = Number(goal.target);
      const cash = (v: string) => whole(lang, v, goal.currency);
      const sub = tl(`${goal.title}: ${cash(goal.sold)} of ${cash(goal.target)}, due ${day(lang, goal.end)}.`, `${goal.title}: ${cash(goal.sold)} de ${cash(goal.target)}, vence el ${day(lang, goal.end)}.`);
      if (Number(goal.sold) >= target) return { head: tl('You have reached your sales goal.', 'Ya alcanzó su meta de ventas.'), sub };
      if (goal.at_this_pace != null && goal.average_a_day != null) {
        const gap = Number(goal.at_this_pace) - target;
        const rate = tl(` You need ${cash(goal.needed_a_day)} a day; the average so far is ${cash(goal.average_a_day)}.`, ` Necesita ${cash(goal.needed_a_day)} por día; el promedio hasta ahora es ${cash(goal.average_a_day)}.`);
        return { sub: sub + rate, head: gap < 0
          ? tl(`At this pace you will finish about ${cash(String(-gap))} short of your goal.`, `A este ritmo le faltarán unos ${cash(String(-gap))} para su meta.`)
          : tl('At this pace you will reach your sales goal.', 'A este ritmo alcanzará su meta de ventas.') };
      }
    }
    return { sub: compared, head: change == null
      ? tl(`${name} sales are ${whole(lang, sales.sales)} so far.`, `Las ventas de ${name} van en ${whole(lang, sales.sales)}.`)
      : change === 0 ? tl(`${name} sales are the same as last year.`, `Las ventas de ${name} son iguales a las del año pasado.`)
        : change > 0 ? tl(`${name} sales are up ${pct(lang, sales.change_pct!)} from last year.`, `Las ventas de ${name} subieron ${pct(lang, sales.change_pct!)} frente al año pasado.`)
          : tl(`${name} sales are down ${pct(lang, sales.change_pct!)} from last year.`, `Las ventas de ${name} bajaron ${pct(lang, sales.change_pct!)} frente al año pasado.`) };
  }
  if (kind === 'rep') {
    const mine = ready(figures['my-customers']);
    if (!mine) return null;
    if (mine.state === 'no_customers') return {
      head: tl('No customers are assigned to you yet.', 'Aún no tiene clientes asignados.'),
      sub: tl('Ask an owner or manager to assign them to you.', 'Pida al dueño o a un gerente que se los asigne.') };
    const first = mine.late[0];
    if (!mine.late_count) return {
      head: tl('None of your customers is late to reorder.', 'Ninguno de sus clientes está atrasado en su pedido.'),
      sub: tl(`${mine.customers_ordered} of ${mine.customers} have ordered this month.`, `${mine.customers_ordered} de ${mine.customers} han pedido este mes.`) };
    return {
      head: mine.late_count === 1 ? tl('One of your customers is late to reorder.', 'Uno de sus clientes está atrasado en su pedido.')
        : tl(`${mine.late_count} of your customers are late to reorder.`, `${mine.late_count} de sus clientes están atrasados en su pedido.`),
      // The copy kept on the phone has the count but no names.
      sub: first ? tl(`Start with ${first.name}. `, `Empiece con ${first.name}. `) + lateText(first) : '' };
  }
  const cash = money(figures.cash);
  if (cash) return {
    head: cash.below_threshold
      ? tl(`Cash may fall to ${whole(lang, cash.lowest, cash.currency)}, below your limit.`, `El efectivo podría bajar a ${whole(lang, cash.lowest, cash.currency)}, por debajo de su límite.`)
      : tl(`The lowest cash in the next ${cash.weeks} weeks is ${whole(lang, cash.lowest, cash.currency)}.`, `El efectivo más bajo en las próximas ${cash.weeks} semanas es ${whole(lang, cash.lowest, cash.currency)}.`),
    sub: tl(`That is the week of ${day(lang, cash.lowest_week_start)}. It is an estimate; payroll, rent and taxes count only if entered as bills.`, `Es la semana del ${day(lang, cash.lowest_week_start)}. Es una estimación; nómina, renta e impuestos cuentan solo si están registrados como facturas.`)
      + (cash.orders_missing ? tl(' Open purchase orders could not be read, so they are not subtracted.', ' No se pudieron leer las órdenes de compra abiertas, así que no están restadas.')
        : cash.partial ? tl(' Some accounts, invoices or bills could not be used, so it is incomplete.', ' Algunas cuentas o facturas no se pudieron usar, así que está incompleto.') : '') };
  const owed = role === 'ar_specialist' ? money(figures.receivables) : null;
  if (owed) return {
    head: tl(`Customers owe ${whole(lang, owed.past_due, owed.currency)} past the due date.`, `Los clientes deben ${whole(lang, owed.past_due, owed.currency)} ya vencidos.`),
    sub: tl(`${whole(lang, owed.over_60, owed.currency)} of it is more than 60 days late.`, `De eso, ${whole(lang, owed.over_60, owed.currency)} tiene más de 60 días de atraso.`) };
  const bills = role === 'ap_specialist' ? money(figures.payables) : null;
  if (bills) return {
    head: tl(`${whole(lang, bills.due_this_week, bills.currency)} in bills is due in the next 7 days.`, `Vencen ${whole(lang, bills.due_this_week, bills.currency)} en facturas en los próximos 7 días.`),
    sub: bills.late_count ? tl(`${bills.late_count} more already late: ${whole(lang, bills.late, bills.currency)}.`, `Otras ${bills.late_count} ya están vencidas: ${whole(lang, bills.late, bills.currency)}.`)
      : tl('No bill is late.', 'Ninguna factura está vencida.') };
  return null;
}

function lateText(c: LateCustomer): string {
  return tl(`It usually orders every ${c.usual_days} days, and its last order was ${c.days_since} days ago.`, `Suele pedir cada ${c.usual_days} días y su último pedido fue hace ${c.days_since} días.`);
}

/** Says so while earlier figures are on the screen, and when they could not be updated. */
export function Freshness({ figures, reload }: { figures: FigureSet; reload: () => void }) {
  const { lang } = useT();
  const old = (Object.values(figures) as Figure<unknown>[]).flatMap((f) => (f.status === 'ready' && f.earlier ? [f] : []));
  if (!old.length) return null;
  const read = old.map((f) => (f.data as { read_at?: string }).read_at ?? '').filter(Boolean).sort()[0];
  const when = read ? formatDate(lang, read, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' }) : '';
  const failed = old.some((f) => f.earlier === 'failed');
  return <p role="status" className="mt-3 flex flex-wrap items-center gap-x-3 text-sm font-medium text-muted">
    <span>{failed ? tl(`Could not update. Figures from ${when}.`, `No se pudo actualizar. Cifras del ${when}.`) : tl(`Figures from ${when}. Updating…`, `Cifras del ${when}. Actualizando…`)}</span>
    {failed && <button type="button" className="min-h-11 font-semibold text-accent-strong" onClick={reload}>{tl('Try again', 'Intentar de nuevo')}</button>}
  </p>;
}

export function TodayHeadline({ kind, role, figures, reload, period }: { kind: HomeKind; role: Role; figures: FigureSet; reload: () => void; period?: Period }) {
  const { lang } = useT();
  const all = Object.values(figures) as Figure<unknown>[];
  const main = headline(kind, role, figures, lang, period);
  const loading = all.some((f) => f.status === 'loading');
  const text = main ?? (loading
    ? { head: tl('Reading your QuickBooks…', 'Leyendo su QuickBooks…'), sub: tl('The first time today can take a minute.', 'La primera vez del día puede tardar un minuto.') }
    : all.some((f) => f.status === 'no_quickbooks')
      ? { head: tl('Connect QuickBooks to see your numbers.', 'Conecte QuickBooks para ver sus cifras.'), sub: kind === 'owner' ? '' : tl('An owner or manager can do this in Settings.', 'El dueño o un gerente puede hacerlo en Configuración.') }
      : all.some((f) => f.status === 'error')
        ? { sub: tl('This does not mean they are zero.', 'Esto no significa que sean cero.'), head: all.some((f) => f.status === 'ready')
          ? tl('Some of your numbers could not be read right now.', 'No se pudieron leer algunas de sus cifras en este momento.')
          : tl('Your numbers could not be read right now.', 'No se pudieron leer sus cifras en este momento.') }
        : !all.some((f) => f.status === 'ready')
          ? { head: tl('Your plan does not include these numbers.', 'Su plan no incluye estas cifras.'), sub: tl('The owner can change the plan in Settings.', 'El dueño puede cambiar el plan en Configuración.') }
          : { head: tl('Choose your currency to see amounts.', 'Elija su moneda para ver los montos.'), sub: '' });
  return <div className="today__headline" aria-live="polite">
    <h2>{text.head}</h2>
    {text.sub && <p>{text.sub}</p>}
    {!loading && all.some((f) => f.status === 'error') && <button type="button" className="today__quiet" onClick={reload}>{tl('Try again', 'Intentar de nuevo')}</button>}
    {!main && !loading && kind === 'owner' && all.some((f) => f.status === 'no_quickbooks') && <Link className="today__button today__button--main" to="/settings">{tl('Connect QuickBooks', 'Conectar QuickBooks')}</Link>}
  </div>;
}

// ── the strip of numbers ──────────────────────────────────────────────────────

interface Tile { label: string; value: string; detail: string; tone?: 'good' | 'bad'; to: string }

function moneyTile<T>(figure: Figure<never> | undefined, label: string, to: string, kind: HomeKind, build: (data: { currency: string } & T) => Omit<Tile, 'label' | 'to'>): Tile | null {
  if (!figure || figure.status === 'hidden') return null;
  const found = figure as Figure<{ state: 'currency_needed'; read_at: string } | ({ state: 'observed'; currency: string; read_at: string } & T)>;
  const data = money<T>(found);
  if (data) return { label, to, ...build(data) };
  if (figure.status === 'ready') return { label, value: '—', to: kind === 'owner' ? '/company-setup' : to,
    detail: kind === 'owner' ? tl('Choose your currency', 'Elija su moneda') : tl('Ask the owner to set the currency', 'Pida al dueño que elija la moneda') };
  return { label, value: figure.status === 'loading' ? '…' : '—', to, detail: waiting(figure.status) };
}

function waiting(status: string): string {
  return status === 'loading' ? tl('Loading', 'Cargando')
    : status === 'no_quickbooks' ? tl('Connect QuickBooks', 'Conecte QuickBooks') : tl('Could not be read', 'No se pudo leer');
}

function changeDetail(lang: Lang, change: string | null, lastYear: string): Pick<Tile, 'detail' | 'tone'> {
  if (change == null) return { detail: tl(`Last year ${whole(lang, lastYear)}`, `Año pasado ${whole(lang, lastYear)}`) };
  const n = Number(change);
  return { tone: n > 0 ? 'good' : n < 0 ? 'bad' : undefined, detail: n === 0 ? tl('Same as last year', 'Igual que el año pasado')
    : n > 0 ? tl(`Up ${pct(lang, change)} from last year`, `Subió ${pct(lang, change)} frente al año pasado`)
      : tl(`Down ${pct(lang, change)} from last year`, `Bajó ${pct(lang, change)} frente al año pasado`) };
}

/** Opens what is behind a money figure, over this screen. */
const behind = (view: MoneyView, ...steps: [string, string][]) => moneyLink({ view, steps: steps.map(([kind, key]) => ({ kind, key })) });

export function tiles(kind: HomeKind, figures: FigureSet, lang: Lang, period?: Period): Tile[] {
  const out: (Tile | null)[] = [];
  const other = kind === 'owner' && period && period.id !== 'mtd' ? period : null;
  // Balances are only known as of today, whatever period is chosen.
  const now = (text: string) => (other ? `${text} ${tl('(today)', '(hoy)')}` : text);
  const [start, end] = other ? [other.start, other.end] : rangeOf('mtd');
  const marginTo = moneyLink({ view: 'margin', start, end, steps: [] });
  const pastDue = () => moneyTile<{ past_due: string; over_60: string }>(figures.receivables as Figure<never>, now(tl('Past due to you', 'Vencido por cobrar')), behind('owed', ['show', 'late']), kind, (d) => ({
    value: whole(lang, d.past_due, d.currency), tone: Number(d.over_60) > 0 ? 'bad' : undefined,
    detail: tl(`${whole(lang, d.over_60, d.currency)} over 60 days`, `${whole(lang, d.over_60, d.currency)} con más de 60 días`) }));
  type CashData = { in_bank: string; lowest: string; lowest_week_start: string; partial: boolean; orders_missing: boolean };
  const lowest = (d: { currency: string } & CashData) => tl(`Lowest ${whole(lang, d.lowest, d.currency)}, week of ${day(lang, d.lowest_week_start)}`, `Mínimo ${whole(lang, d.lowest, d.currency)}, semana del ${day(lang, d.lowest_week_start)}`)
    + (d.orders_missing ? tl(', before purchase orders', ', sin órdenes de compra') : d.partial ? tl(' (incomplete)', ' (incompleto)') : '');
  if (other?.id === 'next_month') {
    const ahead = figures.ahead as Figure<never>;
    type AheadData = { last_year: string; last_year_start: string; last_year_end: string; customers_due: string; customers_due_count: number; bills_due: string; bills_due_count: number };
    const d = money(figures.ahead);
    out.push(moneyTile<AheadData>(ahead, tl('Sales that month last year', 'Ventas de ese mes el año pasado'),
      d ? digLink({ start: d.last_year_start, end: d.last_year_end, steps: [] }) : '/insights/sales-report', kind, (x) => ({ value: whole(lang, x.last_year, x.currency), detail: tl('See what sold', 'Ver qué se vendió') })));
    out.push(moneyTile<AheadData>(ahead, tl('Customer payments due', 'Cobros que vencen'), d ? behind('owed', ['show', `${d.start}..${d.end}`]) : '/finance/planning?tab=collections', kind, (x) => ({
      value: whole(lang, x.customers_due, x.currency), detail: tl(`Open invoices due that month: ${x.customers_due_count}`, `Facturas abiertas que vencen ese mes: ${x.customers_due_count}`) })));
    out.push(moneyTile<AheadData>(ahead, tl('Bills to pay', 'Facturas por pagar'), d ? behind('bills', ['show', `${d.start}..${d.end}`]) : '/finance/planning?tab=ap', kind, (x) => ({
      value: whole(lang, x.bills_due, x.currency), detail: tl(`Bills due that month: ${x.bills_due_count}`, `Facturas que vencen ese mes: ${x.bills_due_count}`) })));
  } else if (kind === 'owner') {
    const f = figures.sales;
    if (f) out.push({ label: other ? tl('Sales', 'Ventas') : tl('Sales this month', 'Ventas de este mes'), to: f.status === 'ready' ? digLink({ start: f.data.start, end: f.data.end, steps: [] }) : `/insights/sales-report?${other ? periodQuery(other) : 'period=mtd'}`,
      ...(f.status === 'ready' ? { value: whole(lang, f.data.sales), ...changeDetail(lang, f.data.change_pct, f.data.last_year) }
        : { value: f.status === 'loading' ? '…' : '—', detail: waiting(f.status) }) });
    out.push(moneyTile<{ margin_pct: string | null; cost_coverage_pct: string | null }>(figures.margin as Figure<never>, tl('Profit margin', 'Margen de ganancia'), marginTo, kind, (d) => ({
      value: d.margin_pct == null ? '—' : `${Number(d.margin_pct).toLocaleString(lang === 'es' ? 'es-419' : 'en-US', { maximumFractionDigits: 1 })}%`,
      detail: d.margin_pct == null ? tl('No product costs for these sales', 'Sin costos de producto para estas ventas')
        : tl(`Cost known for ${pct(lang, d.cost_coverage_pct ?? '0')} of sales`, `Costo conocido en ${pct(lang, d.cost_coverage_pct ?? '0')} de las ventas`) })));
    out.push(pastDue());
    out.push(moneyTile<CashData>(figures.cash as Figure<never>, now(tl('Cash in bank', 'Efectivo en banco')), behind('cash'), kind, (d) => ({ value: whole(lang, d.in_bank, d.currency), detail: lowest(d) })));
  }
  if (kind === 'rep') {
    const f = figures['my-customers'];
    const d = f?.status === 'ready' && f.data.state === 'observed' ? f.data : null;
    if (f && (d || f.status !== 'ready')) {
      const empty = { value: f.status === 'loading' ? '…' : '—', detail: waiting(f.status) };
      out.push({ label: tl('Customers who ordered', 'Clientes que pidieron'), to: '/sales-desk?tab=accounts',
        ...(d ? { value: tl(`${d.customers_ordered} of ${d.customers}`, `${d.customers_ordered} de ${d.customers}`),
          detail: tl(`${d.customers - d.customers_ordered} have not ordered this month`, `${d.customers - d.customers_ordered} no han pedido este mes`) } : empty) });
    }
  }
  if (kind === 'finance') {
    out.push(moneyTile<CashData>(figures.cash as Figure<never>, tl('Cash in bank', 'Efectivo en banco'), behind('cash'), kind, (d) => ({ value: whole(lang, d.in_bank, d.currency), detail: lowest(d) })));
    out.push(pastDue());
    out.push(moneyTile<{ due_this_week: string; due_this_week_count: number; late_count: number }>(figures.payables as Figure<never>, tl('Bills due in 7 days', 'Facturas que vencen en 7 días'), behind('bills', ['show', 'week']), kind, (d) => ({
      value: whole(lang, d.due_this_week, d.currency), tone: d.late_count ? 'bad' : undefined,
      detail: d.late_count ? tl(`${d.due_this_week_count} due, ${d.late_count} already late`, `${d.due_this_week_count} por vencer, ${d.late_count} ya vencidas`)
        : tl(`${d.due_this_week_count} due, none late`, `${d.due_this_week_count} por vencer, ninguna vencida`) })));
  }
  return out.filter((t): t is Tile => t !== null);
}

/** The contest that ends first. Shown only when the rep is in one now. */
function useContest(on: boolean): Tile | null {
  const { lang } = useT();
  const [found, setFound] = useState<{ contest: Contest; me: LeaderRow; reps: number } | null>(null);
  useEffect(() => {
    if (!on) return undefined;
    let active = true;
    void (async () => {
      try {
        const now = new Date().toISOString().slice(0, 10);
        const { contests } = await salesOps.contests();
        const contest = contests.filter((c) => c.period_start <= now && now <= c.period_end)
          .sort((a, b) => a.period_end.localeCompare(b.period_end))[0];
        if (!contest) return;
        const { rows } = await salesOps.leaderboard(contest.id);
        const me = rows.find((r) => r.rep_key); // the server blanks every other rep's name
        if (active && me) setFound({ contest, me, reps: rows.length });
      } catch { /* A contest is extra: the Contests tab says when it cannot be read. */ }
    })();
    return () => { active = false; };
  }, [on]);
  if (!found) return null;
  return { label: found.contest.name, to: '/sales-desk?tab=contests',
    value: tl(`Place ${found.me.rank} of ${found.reps}`, `Lugar ${found.me.rank} de ${found.reps}`),
    detail: tl(`Ends ${day(lang, found.contest.period_end)}`, `Termina el ${day(lang, found.contest.period_end)}`) };
}

// ── do next ───────────────────────────────────────────────────────────────────

interface Step { key: string; title: string; detail: string; why: string; action?: { label: string; to: string }; late?: LateCustomer }

export interface MailCount { open: number; urgent: number; overdue: number }

export function steps(kind: HomeKind, figures: FigureSet, summary: DashboardSummary | null, mail: MailCount | null | undefined, tasks: TaskSummary | null | undefined, lang: Lang): Step[] {
  const out: Step[] = [];
  const owed = money(figures.receivables);
  if (summary?.pending_actions) out.push({ key: 'approvals',
    title: summary.pending_actions === 1 ? tl('1 item waits for your approval', '1 elemento espera su aprobación') : tl(`${summary.pending_actions} items wait for your approval`, `${summary.pending_actions} elementos esperan su aprobación`),
    detail: tl('Nothing is sent until you decide', 'Nada se envía hasta que usted decida'),
    why: tl('Only owners and managers can approve these.', 'Solo dueños y gerentes pueden aprobarlos.'),
    action: { label: tl('Review', 'Revisar'), to: '/inbox' } });
  const cash = money(figures.cash);
  if (cash?.below_threshold) out.push({ key: 'cash',
    title: tl('Cash may fall below your limit', 'El efectivo podría bajar de su límite'),
    detail: tl(`${whole(lang, cash.lowest, cash.currency)} in the lowest week; your limit is ${whole(lang, cash.threshold ?? '0', cash.currency)}`, `${whole(lang, cash.lowest, cash.currency)} en la semana más baja; su límite es ${whole(lang, cash.threshold ?? '0', cash.currency)}`),
    why: tl('From the 13-week forecast: bank balance, plus invoices when each customer usually pays, minus bills and purchase orders.', 'Del pronóstico de 13 semanas: saldo del banco, más facturas cuando cada cliente suele pagar, menos cuentas y órdenes de compra.'),
    action: { label: tl('Open forecast', 'Abrir pronóstico'), to: behind('cash') } });
  for (const row of (owed?.first ?? []).slice(0, kind === 'owner' ? 1 : 3)) out.push({ key: `owed-${row.customer_id}`,
    title: tl(`${row.name} owes ${whole(lang, row.past_due, owed!.currency)} past due`, `${row.name} debe ${whole(lang, row.past_due, owed!.currency)} vencidos`),
    detail: Number(row.over_60) > 0 ? tl(`${whole(lang, row.over_60, owed!.currency)} is more than 60 days late`, `${whole(lang, row.over_60, owed!.currency)} con más de 60 días de atraso`)
      : tl(`Late invoices: ${row.invoices}`, `Facturas vencidas: ${row.invoices}`),
    why: tl('Customers with invoices over 60 days late come first, then the largest amounts.', 'Primero van los clientes con más de 60 días de atraso y luego los montos más grandes.')
      + (row.credit_to_apply ? tl(' QuickBooks also shows a credit or payment not yet applied: apply it before you ask for money.', ' QuickBooks también muestra un crédito o pago sin aplicar: aplíquelo antes de cobrar.') : ''),
    action: { label: tl('See invoices', 'Ver facturas'), to: behind('owed', ['show', 'late'], ['customer', row.customer_id]) } });
  const bills = money(figures.payables);
  for (const row of (bills?.first ?? []).slice(0, 2)) out.push({ key: `bill-${row.bill_id}`,
    title: tl(`Pay ${row.name}: ${whole(lang, row.balance, bills!.currency)}`, `Pagar a ${row.name}: ${whole(lang, row.balance, bills!.currency)}`),
    detail: row.days_late > 0 ? tl(`Days late: ${row.days_late}`, `Días de atraso: ${row.days_late}`) : tl(`Due ${row.due_date ? day(lang, row.due_date) : '—'}`, `Vence el ${row.due_date ? day(lang, row.due_date) : '—'}`),
    why: tl('Late bills come first, then those due soonest. Lion BI does not pay bills.', 'Primero van las facturas vencidas y luego las más próximas. Lion BI no paga facturas.'),
    action: { label: tl('Open the bill', 'Abrir la factura'), to: behind('bills', ['show', 'open'], ['bill', row.bill_id]) } });
  const mine = ready(figures['my-customers']);
  for (const row of mine?.state === 'observed' ? mine.late : []) out.push({ key: `late-${row.id}`, late: row,
    title: tl(`Call ${row.name}`, `Llame a ${row.name}`),
    detail: tl(`Last order ${row.days_since} days ago, usually every ${row.usual_days}`, `Último pedido hace ${row.days_since} días, normalmente cada ${row.usual_days}`),
    why: tl(`Based on ${row.order_days} order days in about a year. The customers who buy the most come first. It is a habit, not a promise.`, `Según ${row.order_days} días con pedidos en cerca de un año. Primero van los clientes que más compran. Es una costumbre, no una promesa.`) });
  // These two come from the stored daily check, not from a fresh read: say when.
  const checked = !summary?.generated_at ? tl('Time of the check is unknown', 'No se sabe la hora de la revisión')
    : tl(`Checked ${formatDate(lang, summary.generated_at, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })}`, `Revisado el ${formatDate(lang, summary.generated_at, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })}`)
      + (summary.snapshot_stale === false ? '' : tl('; may be out of date', '; puede no estar al día'));
  const review = summary?.accounts ? summary.accounts.at_risk + summary.accounts.dormant : 0;
  if (review) out.push({ key: 'accounts',
    title: review === 1 ? tl('1 customer is buying less or has stopped', '1 cliente compra menos o dejó de comprar') : tl(`${review} customers are buying less or have stopped`, `${review} clientes compran menos o dejaron de comprar`),
    detail: checked,
    why: tl('Lion BI compares each customer’s recent orders with its own history. It cannot see the reason.', 'Lion BI compara los pedidos recientes de cada cliente con su historial. No puede ver el motivo.'),
    action: { label: tl('See customers', 'Ver clientes'), to: '/accounts' } });
  const stock = summary?.inventory_alerts.length ?? 0;
  if (kind === 'owner' && stock) out.push({ key: 'stock',
    title: stock === 1 ? tl('1 product is running low', '1 producto se está agotando') : tl(`${stock} products are running low`, `${stock} productos se están agotando`),
    detail: checked,
    why: tl('Stock on hand compared with how fast each product sells.', 'Existencias comparadas con la velocidad de venta de cada producto.'),
    action: { label: tl('See stock', 'Ver inventario'), to: '/inventory' } });
  if (mail?.open) out.push({ key: 'mail',
    title: mail.open === 1 ? tl('1 email needs an answer', '1 correo necesita respuesta') : tl(`${mail.open} emails need an answer`, `${mail.open} correos necesitan respuesta`),
    detail: tl(`High priority: ${mail.urgent}. Overdue: ${mail.overdue}`, `Prioridad alta: ${mail.urgent}. Vencidos: ${mail.overdue}`),
    why: tl('Lola marked these as needing action.', 'Lola los marcó como pendientes de acción.'),
    action: { label: tl('Open email', 'Abrir correo'), to: '/email' } });
  if (tasks?.overdue) out.push({ key: 'tasks',
    title: tasks.overdue === 1 ? tl('1 of your tasks is overdue', '1 de sus tareas está vencida') : tl(`${tasks.overdue} of your tasks are overdue`, `${tasks.overdue} de sus tareas están vencidas`),
    detail: tl(`Open tasks: ${tasks.open}`, `Tareas abiertas: ${tasks.open}`),
    why: tl('Their due date has passed.', 'Su fecha límite ya pasó.'),
    action: { label: tl('Open tasks', 'Abrir tareas'), to: '/tasks' } });
  return out;
}

function AddTask({ customer, first }: { customer: LateCustomer; first: boolean }) {
  const [state, setState] = useState<'idle' | 'saving' | 'saved' | 'failed'>('idle');
  if (state === 'saved') return <Link className="today__button" to="/tasks" role="status">{tl('Added. See my tasks', 'Agregado. Ver mis tareas')}</Link>;
  const add = async () => {
    setState('saving');
    const due = new Date();
    due.setDate(due.getDate() + 1);
    due.setHours(9, 0, 0, 0);
    try {
      await workspace.createTask({ title: tl(`Call ${customer.name}`, `Llamar a ${customer.name}`).slice(0, 200), details: lateText(customer), due_at: due.toISOString() });
      setState('saved');
    } catch { setState('failed'); }
  };
  return <button type="button" className={`today__button ${first ? 'today__button--main' : ''}`} disabled={state === 'saving'} onClick={() => void add()}>
    {state === 'failed' ? tl('Not saved. Try again', 'No se guardó. Reintentar') : tl('Remind me tomorrow', 'Recordarme mañana')}
  </button>;
}

function StepRow({ step, first }: { step: Step; first: boolean }) {
  const [why, setWhy] = useState(false);
  return <li>
    <div className="today__step-text">
      <p className="today__step-title">{step.title}</p>
      <p>{step.detail}</p>
      {why && <p id={`why-${step.key}`} className="today__why">{step.why}</p>}
    </div>
    <button type="button" className="today__quiet" aria-expanded={why} aria-controls={why ? `why-${step.key}` : undefined}
      aria-label={tl(`Why this? ${step.title}`, `¿Por qué? ${step.title}`)} onClick={() => setWhy(!why)}>{tl('Why this?', '¿Por qué?')}</button>
    {step.late ? <AddTask customer={step.late} first={first} />
      : step.action && <Link className={`today__button ${first ? 'today__button--main' : ''}`} to={step.action.to} aria-label={`${step.action.label}: ${step.title}`}>{step.action.label}</Link>}
  </li>;
}

// ── bars ──────────────────────────────────────────────────────────────────────

function Bars({ title, note, rows }: { title: string; note: string; rows: { key: string; label: string; amount: number; text: string; to?: string }[] }) {
  const max = Math.max(...rows.map((r) => Math.abs(r.amount)), 1);
  return <section className="today__section" aria-label={title}>
    <h2>{title}</h2>
    <ul className="today__bars">
      {rows.map((r) => <li key={r.key}>
        {r.to ? <Link to={r.to}>{r.label}</Link> : <span>{r.label}</span>}
        <span className="today__track" aria-hidden="true"><i style={{ width: `${Math.max(Math.abs(r.amount) / max * 100, r.amount ? 1 : 0)}%` }} className={r.amount < 0 ? 'today__down' : ''} /></span>
        <strong>{r.text}</strong>
      </li>)}
    </ul>
    <p className="today__note">{note}</p>
  </section>;
}

function MoverBars({ title, movers, link }: { title: string; movers: Mover[]; link?: { start: string; end: string } }) {
  const { lang } = useT();
  return <Bars title={title} note={tl('Sales after credits, refunds and discounts, before tax. Compared with the same dates last year.', 'Ventas después de créditos, reembolsos y descuentos, antes de impuestos. Comparadas con las mismas fechas del año pasado.')}
    rows={movers.map((m) => ({ key: m.id, label: m.name, amount: Number(m.change),
      text: formatCurrency(lang, Number(m.change), 'USD', { maximumFractionDigits: 0, signDisplay: 'exceptZero' }),
      to: link ? digLink({ ...link, steps: [{ kind: 'account', key: m.id }] }) : undefined }))} />;
}

// ── the page body ─────────────────────────────────────────────────────────────

export function TodayBody({ kind, figures, summary, summaryMissing, mail, period }: {
  kind: HomeKind; period?: Period; figures: FigureSet; summary: DashboardSummary | null; summaryMissing: ReactNode; mail: MailCount | null | undefined;
}) {
  const { lang } = useT();
  const [tasks, setTasks] = useState<TaskSummary | null>(); // undefined: still reading; null: could not be read
  const [all, setAll] = useState(false);
  const contest = useContest(kind === 'rep');
  useEffect(() => {
    let active = true;
    workspace.tasks('mine').then((r) => { if (active) setTasks(r?.summary ?? null); }).catch(() => { if (active) setTasks(null); });
    return () => { active = false; };
  }, []);

  const strip = [...tiles(kind, figures, lang, period), ...(contest ? [contest] : [])];
  const todo = steps(kind, figures, summary, mail, tasks, lang);
  const sources = Object.values(figures);
  const loading = sources.some((f) => f.status === 'loading' || (f.status === 'ready' && f.earlier === 'updating')) || tasks === undefined
    || (kind === 'owner' && (mail === undefined || (!summary && !summaryMissing)));
  // An all-clear is only honest when every source answered.
  const broken = sources.some((f) => f.status === 'error' || f.status === 'no_quickbooks' || (f.status === 'ready' && f.earlier === 'failed')
    || (f.status === 'ready' && ((f.data as { state?: string }).state === 'currency_needed' || (f.data as { partial?: boolean }).partial === true)))
    || tasks === null || (kind === 'owner' && mail === null) || Boolean(summaryMissing);
  const month = kind === 'owner' ? ready(figures.sales) : ready(figures['my-customers']);
  const movers = month && 'movers' in month && !(kind === 'owner' && period?.id === 'next_month') ? month.movers : [];
  const owed = kind === 'finance' ? money(figures.receivables) : null;
  const read = Object.values(figures).flatMap((f) => (f.status === 'ready' ? [(f.data as { read_at?: string }).read_at ?? ''] : [])).filter(Boolean).sort()[0];
  const leftOut = (money(figures.receivables)?.left_out ?? 0) + (money(figures.payables)?.left_out ?? 0) + (money(figures.ahead)?.left_out ?? 0);
  const buckets: [Bucket, string][] = [['days_1_30', tl('1 to 30 days', '1 a 30 días')], ['days_31_60', tl('31 to 60 days', '31 a 60 días')],
    ['days_61_90', tl('61 to 90 days', '61 a 90 días')], ['days_91_plus', tl('Over 90 days', 'Más de 90 días')]];

  return <div className="today">
    {strip.length > 0 && <div className="today__strip" style={{ '--tiles': strip.length } as React.CSSProperties}>
      {strip.map((t) => <Link key={t.label} to={t.to}>
        <span>{t.label}</span><strong>{t.value}</strong><span className={t.tone ? `today__${t.tone}` : ''}>{t.detail}</span>
      </Link>)}
    </div>}

    <section className="today__section" aria-labelledby="today-next">
      <h2 id="today-next">{tl('Do next', 'Qué hacer ahora')}</h2>
      {summaryMissing}
      {todo.length > 0 ? <ul className="today__steps">{(all ? todo : todo.slice(0, 4)).map((s, i) => <StepRow key={s.key} step={s} first={i === 0} />)}</ul>
        : <p className="today__note">{loading ? tl('Checking…', 'Revisando…')
          : broken ? tl('Some sources could not be read, so this list may be incomplete.', 'No se pudieron leer algunas fuentes, así que esta lista puede estar incompleta.')
            : tl('Nothing needs you right now.', 'Nada requiere su atención en este momento.')}</p>}
      {todo.length > 4 && <button type="button" className="today__quiet" onClick={() => setAll(!all)}>
        {all ? tl('Show fewer', 'Ver menos') : tl(`Show ${todo.length - 4} more`, `Ver ${todo.length - 4} más`)}</button>}
    </section>

    {movers.length > 0 && <MoverBars link={month && 'start' in month ? { start: month.start, end: month.end } : undefined} movers={movers}
      title={kind === 'rep' ? tl('My customers that changed the most', 'Mis clientes que más cambiaron') : tl('Customers that changed the most', 'Clientes que más cambiaron')} />}
    {owed && Number(owed.past_due) > 0 && <Bars title={tl('Past due by age', 'Vencido por antigüedad')}
      note={tl('Open customer invoices after their due date.', 'Facturas de clientes abiertas después de su fecha de vencimiento.')}
      rows={buckets.map(([key, label]) => ({ key, label, to: Number(owed.buckets[key]) ? behind('owed', ['show', key]) : undefined, amount: Number(owed.buckets[key]), text: whole(lang, owed.buckets[key], owed.currency) }))} />}

    {read && <p className="today__note">
      {tl(`Read from QuickBooks at ${formatDate(lang, read, { hour: 'numeric', minute: '2-digit' })}`, `Leído de QuickBooks a las ${formatDate(lang, read, { hour: 'numeric', minute: '2-digit' })}`)}
      {leftOut > 0 && ` · ${tl(`Invoices and bills left out (another currency or missing details): ${leftOut}`, `Facturas no incluidas (otra moneda o datos faltantes): ${leftOut}`)}`}
    </p>}
  </div>;
}
