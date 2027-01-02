import { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { api } from '../lib/api';
import { PeriodPicker } from '../components/ui/PeriodPicker';
import { rangeOf, usePeriod } from '../lib/period';
import { useMoney, type MoneyPlace, type MoneyView } from '../lib/money';
import { CollectionsPanel } from './CollectionsPanel';
import { tl, useT } from '../lib/i18n';

/** Read-only finance planning: AP, 13-week cash, margins and brand P&L.
 *  Amounts arrive as exact decimal strings and are shown as-is (no float math). */

type Tab = 'collections' | 'ap' | 'cash' | 'margins' | 'brand';
type Json = Record<string, unknown>;

const TABS: Array<{ id: Tab; label: [string, string] }> = [
  { id: 'ap', label: ['Bills to pay', 'Facturas por pagar'] },
  { id: 'collections', label: ['Money to collect', 'Por cobrar'] },
  { id: 'cash', label: ['Cash forecast', 'Pronóstico de efectivo'] },
  { id: 'margins', label: [tl('Margins', 'Márgenes'), 'Márgenes'] },
  { id: 'brand', label: [tl('Brand P&L', 'Resultados por marca'), 'Resultados por marca'] },
];
const DIMENSIONS: Record<string, [string, string]> = {
  brand: ['brand', 'marca'], sku: ['sku', 'producto'], account: ['account', 'cliente'], rep: ['rep', 'vendedor'], territory: ['territory', 'territorio'],
};

const ninetyDays = () => { const [start, end] = rangeOf('90d'); return { start, end }; };

export function pathFor(tab: Tab, currency: string, dimension: string, { start, end } = ninetyDays()): string {
  // Wait for all three letters: a half-typed code is not a currency.
  const cur = currency.length === 3 ? `currency=${encodeURIComponent(currency)}` : '';
  const period = `start=${start}&end=${end}`;
  if (tab === 'ap') return `/api/finance/planning/ap?${cur}`;
  if (tab === 'cash') return `/api/finance/planning/cash-forecast?${cur}`;
  if (tab === 'margins') return `/api/finance/planning/margins?${period}&dimension=${dimension}&${cur}`;
  return `/api/finance/planning/brand-pnl?${period}&${cur}`;
}

const card = 'rounded-2xl border border-line bg-white p-5';
const th = 'px-3 py-2 text-left text-xs font-medium text-muted';
const td = 'px-3 py-2 text-sm text-ink';

/** ``go`` opens what is behind a cell. */
type Column = [string, string, ((row: Json) => (() => void) | undefined)?];
const press = 'rounded text-left text-accent-strong underline decoration-line-strong underline-offset-4 hover:decoration-current';

function Table({ columns, rows }: { columns: Column[]; rows: Json[] }) {
  if (!rows.length) return <p className="text-sm text-muted">{tl('Nothing to show.', 'No hay nada que mostrar.')}</p>;
  return <div className="overflow-x-auto"><table className="w-full">
    <thead><tr>{columns.map(([, label]) => <th key={label} className={th}>{label}</th>)}</tr></thead>
    <tbody>{rows.map((row, i) => <tr key={i} className="border-t border-line">
      {columns.map(([key, , go]) => { const text = String(row[key] ?? '—'), open = go?.(row);
        return <td key={key} className={td}>{open && text !== '—' ? <button type="button" className={`${press} min-h-6`} onClick={open}>{text}</button> : text}</td>; })}
    </tr>)}</tbody>
  </table></div>;
}

function Stat({ label, value, go }: { label: string; value: unknown; go?: () => void }) {
  const text = value == null ? '—' : String(value);
  return <div><dt className="text-xs text-muted">{label}</dt>
    <dd className="text-xl font-semibold text-ink">{go && value != null ? <button type="button" className={press} onClick={go}>{text}</button> : text}</dd></div>;
}

export function FinancePlanning() {
  useT();
  // The open tab is in the address, so Home and bookmarks can link to it.
  const [params, setParams] = useSearchParams();
  const tab = TABS.find((t) => t.id === params.get('tab'))?.id ?? 'ap';
  const [period, setPeriod] = usePeriod('90d');
  const setTab = (next: Tab) => setParams((old) => { const out = new URLSearchParams(old); out.set('tab', next); return out; }, { replace: true });
  const [currency, setCurrency] = useState('');
  const [dimension, setDimension] = useState<string>('brand');
  const { start, end } = period;
  const [data, setData] = useState<Json | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    let active = true;
    setData(null);
    setError(false);
    if (tab === 'collections') return undefined; // that view reads its own data
    api.get<Json>(pathFor(tab, currency, dimension, { start, end }))
      .then((r) => { if (active) setData(r); })
      .catch(() => { if (active) setError(true); });
    return () => { active = false; };
  }, [tab, currency, dimension, start, end]);

  const { open } = useMoney();
  const typed = currency.length === 3 ? currency : undefined;
  const go = (view: MoneyView, ...steps: [string, unknown][]) => () => open({ view, currency: typed, steps: steps.map(([kind, key]) => ({ kind, key: String(key) })) });
  const margin = (...steps: MoneyPlace['steps']) => () => open({ view: 'margin', currency: typed, start, end, steps });
  const vendor = (show: string) => (row: Json) => go('bills', ['show', show], ['vendor', row.vendor_id]);
  const bill = (show: string) => (row: Json) => go('bills', ['show', show], ['vendor', row.vendor_id], ['bill', row.source_bill_id]);
  const week = (part?: string) => (row: Json) => go('cash', ...(part ? [['part', part] as [string, unknown]] : []), ['week', row.week]);
  const inGroup = (row: Json) => margin({ kind: dimension, key: String(row.key) });
  const inBrand = (row: Json) => margin({ kind: 'brand', key: String(row.brand) });
  const unavailable = data?.report_status === 'unavailable';
  const cur = String(data?.currency ?? '');

  return <div className="h-full overflow-y-auto bg-canvas p-5 text-ink md:p-8">
    <div className="mx-auto max-w-6xl space-y-6">
      <header>
        <h1 className="text-2xl font-semibold text-ink">{tl('Lola · Finance Planning', 'Lola · Planificación financiera')}</h1>
        <p className="mt-2 text-sm text-muted">{tl('Read-only views from your QuickBooks. Estimates, not certified statements.', 'Vistas de solo lectura de su QuickBooks. Son estimaciones, no estados certificados.')}</p>
      </header>
      <div className="flex flex-wrap items-center gap-2" role="tablist">
        {TABS.map((t) => <button key={t.id} role="tab" aria-selected={tab === t.id} onClick={() => setTab(t.id)}
          className={`rounded-full px-4 py-1.5 text-sm ${tab === t.id ? 'bg-accent text-white' : 'border border-line text-muted'}`}>{tl(t.label[0], t.label[1])}</button>)}
        <label className="ml-auto text-sm text-muted">{tl('Currency', 'Moneda')}{' '}
          <input aria-label={tl('Currency', 'Moneda')} value={currency} maxLength={3} placeholder={String(data?.currency ?? 'USD')}
            onChange={(e) => setCurrency(e.target.value.toUpperCase().replace(/[^A-Z]/g, ''))}
            className="w-16 rounded border border-line bg-white px-2 py-1 text-ink" />
        </label>
        {tab === 'margins' && <select aria-label={tl('Group by', 'Agrupar por')} value={dimension} onChange={(e) => setDimension(e.target.value)}
          className="rounded border border-line bg-white px-2 py-1 text-sm text-ink">
          {Object.entries(DIMENSIONS).map(([d, name]) => <option key={d} value={d}>{tl(name[0], name[1])}</option>)}</select>}
      </div>

      {(tab === 'margins' || tab === 'brand') ? <PeriodPicker value={period} onChange={setPeriod} />
        : <p className="text-sm text-muted">{tab === 'cash' ? tl('From today, for the next 13 weeks.', 'Desde hoy, para las próximas 13 semanas.')
          : tl('As of today. QuickBooks keeps the current balance only.', 'Al día de hoy. QuickBooks solo guarda el saldo actual.')}</p>}

      {error && <div role="alert" className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-amber-900">
        {tl('This finance view is unavailable or not part of your role. No zero balances are implied.', 'Esta vista financiera no está disponible o no es parte de su puesto. No significa que los saldos sean cero.')}
      </div>}
      {tab === 'collections' && <CollectionsPanel currency={currency} />}
      {!error && !data && tab !== 'collections' && <p role="status">{tl('Reading your QuickBooks…', 'Leyendo su QuickBooks…')}</p>}
      {unavailable && <p role="status" className={card}>
        {tl('Confirm your QuickBooks currency (type it above, or ask the owner to set it in Finance settings) to see amounts.', 'Confirme la moneda de su QuickBooks (escríbala arriba o pida al dueño que la configure en Configuración de la empresa) para ver los montos.')}
      </p>}

      {data && !unavailable && <>
        <p className="text-xs text-muted">{tl('Source', 'Fuente')}: {String(data.source_system)} · {tl('as of', 'al')} {String(data.as_of ?? data.end ?? '')} · {cur} · {tl('not reconciled to the ledger', 'sin conciliar con el libro mayor')}</p>

        {tab === 'ap' && <>
          <dl className={`${card} grid grid-cols-2 gap-4 md:grid-cols-4`}>
            <Stat label={tl('Open bills', 'Facturas por pagar abiertas')} value={data.open_total} go={go('bills', ['show', 'open'])} /><Stat label={tl('Overdue', 'Vencido')} value={data.overdue_total} go={go('bills', ['show', 'late'])} />
            <Stat label={tl('Due this week', 'Vence esta semana')} value={data.due_this_week_total} go={go('bills', ['show', 'week'])} /><Stat label={tl('Unapplied vendor credits', 'Créditos de proveedores sin aplicar')} value={data.vendor_credits_available} go={go('bills', ['show', 'credits'])} />
          </dl>
          <section className={card} aria-label={tl('Due this week', 'Vence esta semana')}><h2 className="mb-3 font-semibold">{tl('Due this week', 'Vence esta semana')}</h2>
            <Table columns={[['due_date', tl('Due', 'Vence')], ['vendor_name', tl('Vendor', 'Proveedor'), vendor('week')], ['category', tl('Type', 'Tipo')], ['balance', tl('Amount', 'Monto'), bill('week')]]} rows={(data.due_this_week as Json[]) ?? []} /></section>
          <section className={card} aria-label={tl('Overdue bills', 'Facturas vencidas')}><h2 className="mb-3 font-semibold">{tl('Overdue', 'Vencido')}</h2>
            <Table columns={[['days_overdue', tl('Days late', 'Días de atraso')], ['vendor_name', tl('Vendor', 'Proveedor'), vendor('late')], ['category', tl('Type', 'Tipo')], ['balance', tl('Amount', 'Monto'), bill('late')]]} rows={(data.overdue as Json[]) ?? []} /></section>
        </>}

        {tab === 'cash' && <>
          {Boolean(data.alert) && <div role="alert" className="rounded-xl border border-red-200 bg-red-50 p-4 text-red-800">{String((data.alert as Json).message)}</div>}
          <dl className={`${card} grid grid-cols-2 gap-4 md:grid-cols-4`}>
            <Stat label={tl('Opening cash', 'Efectivo inicial')} value={data.opening_cash} go={go('cash', ['part', 'bank'])} /><Stat label={tl('Low-cash threshold', 'Límite de efectivo bajo')} value={data.low_cash_threshold ?? tl('not set', 'sin definir')} />
            <Stat label={tl('Lowest week', 'Semana más baja')} value={(data.lowest_week as Json | null)?.closing} go={go('cash', ['week', (data.lowest_week as Json | null)?.week])} /><Stat label={tl('Doubtful (left out)', 'Cobro dudoso (no incluido)')} value={data.doubtful_total} go={go('cash', ['part', 'doubtful'])} />
          </dl>
          <section className={card} aria-label={tl('13 weeks', '13 semanas')}>
            <Table columns={[['week', tl('Week', 'Semana')], ['week_start', tl('Starts', 'Empieza'), week()], ['collections', tl('Money in', 'Entradas'), week('collections')], ['bills', tl('Bills', 'Facturas'), week('bills')], ['purchase_orders', tl('POs', 'Órdenes'), week('purchase_orders')], ['closing', tl('Closing', 'Cierre'), week()]]} rows={(data.weeks as Json[]) ?? []} />
          </section>
          <ul className="list-disc pl-5 text-xs text-muted">{((data.assumptions as string[]) ?? []).map((a) => <li key={a}>{a}</li>)}</ul>
        </>}

        {tab === 'margins' && Boolean(data.totals) && <dl className={`${card} grid grid-cols-2 gap-4 md:grid-cols-4`}>
          <Stat label={tl('Net revenue', 'Ventas netas')} value={(data.totals as Json).net_revenue} go={margin()} />
          <Stat label={tl('Gross margin', 'Margen bruto')} value={(data.totals as Json).gross_margin} go={margin()} />
          <Stat label={tl('Margin %', 'Margen %')} value={(data.totals as Json).gross_margin_pct} go={margin()} />
          <Stat label={tl('Cost coverage %', 'Cobertura de costo %')} value={(data.totals as Json).cost_coverage_pct} />
        </dl>}
        {tab === 'margins' && <section className={card} aria-label={tl('Margins', 'Márgenes')}>
          <Table columns={[['label', tl(DIMENSIONS[dimension][0], DIMENSIONS[dimension][1]), inGroup], ['net_revenue', tl('Net revenue', 'Ventas netas'), inGroup], ['credits_and_returns', tl('Credits & returns', 'Créditos y devoluciones')], ['gross_margin', tl('Gross margin', 'Margen bruto'), inGroup], ['gross_margin_pct', tl('Margin %', 'Margen %'), inGroup], ['cost_coverage_pct', tl('Cost coverage %', 'Cobertura de costo %')]]} rows={(data.rows as Json[]) ?? []} />
        </section>}

        {tab === 'brand' && <>
          <section className={card} aria-label={tl('Brand P&L', 'Resultados por marca')}>
            <Table columns={[['brand', tl('Brand', 'Marca'), inBrand], ['net_revenue', tl('Net revenue', 'Ventas netas'), inBrand], ['gross_margin', tl('Gross margin', 'Margen bruto'), inBrand], ['allocated_costs', tl('Allocated costs', 'Costos asignados')], ['brand_profit', tl('Brand profit', 'Ganancia de la marca')]]} rows={(data.rows as Json[]) ?? []} />
          </section>
          <ul className="list-disc pl-5 text-xs text-muted">
            {((data.explanations as Json[]) ?? []).map((e) => <li key={String(e.pool)}>{String(e.explanation)} ({String(e.amount)})</li>)}
            {((data.notes as string[]) ?? []).map((n) => <li key={n}>{n}</li>)}
          </ul>
        </>}
      </>}
    </div>
  </div>;
}
