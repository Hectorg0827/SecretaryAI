import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { ArrowDown, ArrowUp, ArrowUpRight, ChevronRight, RefreshCw, SlidersHorizontal } from 'lucide-react';
import { api, type DashboardSummary } from '../../lib/api';
import { formatCurrency, formatDate, formatNumber, tl, useT } from '../../lib/i18n';
import { verifiedDashboardSummary } from '../../lib/sourceEvidence';
import type { Role } from '../../hooks/useAuth';
import type { InsightModule } from './registry';
import { EMPTY_FILTERS, groupRows, highlights, presetRange, trend, type GroupBy, type ReportData } from './salesReport';
import { SalesTrend } from './SalesTrend';
import { GoalScorecard, type PeriodGoal } from './GoalScorecard';
import type { ReceivablesResponse } from './modules/receivables';

export type Widget = 'sales' | 'goals' | 'trend' | 'breakdown' | 'customers' | 'inventory' | 'finance';
const WIDGETS: Widget[] = ['sales', 'goals', 'trend', 'breakdown', 'customers', 'inventory', 'finance'];
type Period = 'mtd' | 'qtd' | 'ytd' | 'last_month';
const periods: Period[] = ['mtd', 'qtd', 'ytd', 'last_month'];
const card = 'min-w-0 rounded-xl border border-slate-200 bg-white p-4';
const control = 'rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800 hover:bg-slate-50';
const widgetLabel = (w: Widget) => ({
  sales: tl('Performance indicators', 'Indicadores de ventas'),
  goals: tl('Sales goals', 'Metas de ventas'),
  trend: tl('Sales trend', 'Tendencia de ventas'),
  breakdown: tl('Sales breakdown', 'Desglose de ventas'),
  customers: tl('Account health', 'Salud de cuentas'),
  inventory: tl('Inventory watch', 'Inventario'),
  finance: tl('Finance reports', 'Informes financieros'),
}[w]);
const periodLabel = (p: Period) => ({
  mtd: tl('Month to date', 'Mes a la fecha'), qtd: tl('Quarter to date', 'Trimestre a la fecha'),
  ytd: tl('Year to date', 'Año a la fecha'), last_month: tl('Last month', 'Mes pasado'),
}[p]);
const groupLabel = (g: GroupBy) => ({
  customer: tl('Customers', 'Clientes'), brand: tl('Brands', 'Marcas'),
  product: tl('Products', 'Productos'), rep: tl('Reps', 'Vendedores'),
}[g]);

/** Preferences control presentation only; never grant a capability or cache data. */
export function allowedWidgets(role: Role, modules: InsightModule[]): Widget[] {
  const has = (slug: string) => modules.some(m => m.meta.slug === slug && m.meta.roles.includes(role));
  const executive = role === 'owner' || role === 'manager';
  return WIDGETS.filter(w => {
    if (w === 'sales' || w === 'trend' || w === 'breakdown') return executive && has('sales-report');
    if (w === 'goals') return executive && has('goals-and-watch') && has('sales-report');
    if (w === 'finance') return executive && has('receivables');
    if (w === 'customers') return executive || role === 'back_office';
    return executive || role === 'back_office'; // rep inventory alerts are not established as territory-scoped
  });
}
export function cleanLayout(value: unknown, allowed: Widget[]): Widget[] {
  return Array.isArray(value)
    ? [...new Set(value.filter((v): v is Widget => allowed.includes(v as Widget)))]
    : allowed;
}
export function preferenceKey(token: string): string | null {
  try {
    const raw = token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/');
    const { sub, company_id, role } = JSON.parse(atob(raw));
    if (![sub, company_id, role].every(v => typeof v === 'string' && v.length > 0)) return null;
    return 'lionbi.report-layout.v1:' + JSON.stringify([company_id, sub, role]);
  } catch { return null; }
}
function readLayout(key: string | null, allowed: Widget[]) {
  try { return cleanLayout(key ? JSON.parse(localStorage.getItem(key) ?? 'null') : null, allowed); }
  catch { return allowed; }
}
type Resource<T> = { key: string; value: T | null; error: boolean; loading: boolean };
/** Do not show the prior period's response while a new request is outstanding. */
function useResource<T>(path: string | null, revision: number) {
  const key = path ? JSON.stringify([path, revision]) : '';
  const [state, setState] = useState<Resource<T>>({ key: '', value: null, error: false, loading: false });
  useEffect(() => {
    if (!path) return;
    let active = true;
    api.get<T>(path).then(value => {
      if (active) setState({ key, value, error: false, loading: false });
    }).catch(() => {
      if (active) setState({ key, value: null, error: true, loading: false });
    });
    return () => { active = false; };
  }, [path, key]);
  return state.key === key ? state : { key, value: null, error: false, loading: Boolean(path) };
}
interface SalesData extends ReportData {
  source: string; rep_field: string; quality?: { lines_skipped?: number }; generated_at?: string;
}
const amount = (lang: ReturnType<typeof useT>['lang'], n: number) =>
  formatCurrency(lang, n, 'USD', { maximumFractionDigits: 0 });
function Empty({ loading, children }: { loading?: boolean; children?: ReactNode }) {
  return <div role={loading ? 'status' : undefined} className="rounded-lg border border-dashed border-slate-200 p-4 text-sm text-slate-600">
    {loading ? tl('Loading QuickBooks data…', 'Cargando datos de QuickBooks…') : children ?? tl('Data unavailable', 'Datos no disponibles')}
  </div>;
}
function WidgetHeading({ title, to }: { title: string; to: string }) {
  return <div className="mb-3 flex items-center justify-between gap-2">
    <h2 className="font-semibold text-slate-900">{title}</h2>
    <Link to={to} className="inline-flex items-center gap-1 text-xs font-medium text-blue-700">{tl('View report', 'Ver informe')}<ChevronRight size={14} aria-hidden="true" /></Link>
  </div>;
}
function Metric({ label, value, note, to }: { label: string; value: string; note?: string; to: string }) {
  return <Link to={to} className={card + ' block hover:border-blue-300'}>
    <div className="text-xs font-medium text-slate-600">{label}</div>
    <div className="mt-2 flex items-center justify-between gap-2">
      <span className="text-2xl font-semibold tabular-nums text-slate-900">{value}</span>
      <ArrowUpRight size={15} className="shrink-0 text-blue-700" aria-hidden="true" />
    </div>
    {note && <div className="mt-1 text-xs text-slate-600">{note}</div>}
  </Link>;
}
export function ReportCommandCenter({ modules, role }: { modules: InsightModule[]; role: Role }) {
  const { lang } = useT();
  const allowed = allowedWidgets(role, modules);
  const identity = preferenceKey(localStorage.getItem('secretary_token') ?? '');
  const [saved, setSaved] = useState(() => readLayout(identity, allowed));
  const layout = cleanLayout(saved, allowed);
  const [period, setPeriod] = useState<Period>('mtd');
  const [group, setGroup] = useState<GroupBy>('brand');
  const [revision, setRevision] = useState(0);
  const [editing, setEditing] = useState(false);
  const [query, setQuery] = useState('');
  const [currency, setCurrency] = useState('');
  const [library, setLibrary] = useState(false);
  const [start, end] = presetRange(period);
  const wantsSales = layout.some(w => w === 'sales' || w === 'trend' || w === 'breakdown');
  const wantsSnapshot = layout.some(w => w === 'customers' || w === 'inventory');
  const sales = useResource<SalesData>(wantsSales ? '/api/insights/sales-report?start=' + start + '&end=' + end : null, revision);
  const goals = useResource<{ goals: PeriodGoal[] }>(layout.includes('goals') ? '/api/leadership/goals' : null, revision);
  const snapshot = useResource<DashboardSummary>(wantsSnapshot ? '/api/dashboard/summary' : null, revision);
  // Unknown, partial, or stale source coverage must never produce an all-clear KPI.
  const snap = verifiedDashboardSummary(snapshot.value);
  const receivables = useResource<ReceivablesResponse>(layout.includes('finance') && currency ? '/api/insights/receivables?currency=' + currency : null, revision);
  const ar = receivables.value?.currency === currency && receivables.value.coverage_complete === true && receivables.value.aging_status === 'available_unreconciled' ? receivables.value : null;
  const data = sales.value?.source === 'connected_data' && Array.isArray(sales.value.facts)
    && sales.value.period?.start === start && sales.value.period?.end === end
    && sales.value.quality?.lines_skipped === 0 ? sales.value : null;
  const hl = useMemo(() => data ? highlights(data, EMPTY_FILTERS) : null, [data]);
  const points = useMemo(() => data ? trend(data, EMPTY_FILTERS) : null, [data]);
  const activeGroup: GroupBy = group === 'rep' && data?.rep_field !== 'configured' ? 'brand' : group;
  const breakdown = useMemo(() => data ? groupRows(data, activeGroup, EMPTY_FILTERS).slice(0, 5) : [], [data, activeGroup]);
  const update = (next: Widget[]) => {
    const clean = cleanLayout(next, allowed);
    setSaved(clean);
    try { if (identity) localStorage.setItem(identity, JSON.stringify(clean)); } catch { /* presentation works without persistence */ }
  };
  const move = (w: Widget, delta: number) => {
    const i = layout.indexOf(w), j = i + delta;
    if (i < 0 || j < 0 || j >= layout.length) return;
    const next = [...layout]; [next[i], next[j]] = [next[j], next[i]]; update(next);
  };
  const salesLink = (by?: GroupBy, key?: string) => '/insights/sales-report?' + new URLSearchParams({
    period, ...(by ? { by } : {}), ...(by && key !== undefined ? { [by]: key || '(blank)' } : {}),
  }).toString();
  const unavailable = tl('Source unavailable or incomplete. Open the report to review details.', 'Fuente no disponible o incompleta. Abra el informe para revisar los detalles.');
  const fmt = (n: number) => amount(lang, n);
  const arMoney = (n: number | null) => n === null ? '—' : formatCurrency(lang, n, currency, { maximumFractionDigits: 0 });
  const visibleReports = modules.filter(m => [m.meta.title, m.meta.description, m.meta.group].join(' ').toLowerCase().includes(query.trim().toLowerCase()));
  return <div className="mx-auto max-w-screen-2xl space-y-4 p-4 sm:p-6">
    <header className="flex flex-wrap items-start justify-between gap-3">
      <div><h1 className="text-2xl font-semibold text-slate-900">{tl('Business command center', 'Centro de control')}</h1>
        <p className="mt-1 text-xs text-slate-600">{tl('QuickBooks reports · Read only', 'Informes de QuickBooks · Solo lectura')}</p></div>
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" className={control + ' inline-flex items-center gap-2'} onClick={() => setRevision(r => r + 1)}><RefreshCw size={15} aria-hidden="true" />{tl('Reload', 'Recargar')}</button>
        <button type="button" className={control + ' inline-flex items-center gap-2'} aria-expanded={editing} onClick={() => setEditing(v => !v)}><SlidersHorizontal size={15} aria-hidden="true" />{tl('Customize', 'Personalizar')}</button>
        <Link to="/insights/secure-overview" className={control}>{tl('Verified overview', 'Resumen verificado')}</Link>
        <Link to="/insights/report-studio" className={control}>{tl('Report Studio', 'Estudio de informes')}</Link>
        <Link to="/insights/my-reports" className={control}>{tl('My reports', 'Mis informes')}</Link>
        <button type="button" className="rounded-lg bg-blue-700 px-3 py-2 text-sm font-medium text-white" aria-expanded={library} onClick={() => setLibrary(v => !v)}>{tl('All reports', 'Todos los informes')}</button>
      </div>
    </header>
    {editing && <section aria-label={tl('Customize command center', 'Personalizar centro')} className={card + ' space-y-2'}>
      <div className="flex justify-between gap-2"><h2 className="font-semibold">{tl('Your widgets', 'Tus paneles')}</h2><button type="button" className="text-sm text-blue-700 underline" onClick={() => update(allowed)}>{tl('Reset layout', 'Restablecer')}</button></div>
      {[...layout, ...allowed.filter(w => !layout.includes(w))].map(w => <div key={w} className="flex flex-wrap items-center justify-between gap-2">
        <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={layout.includes(w)} onChange={e => update(e.target.checked ? [...layout, w] : layout.filter(x => x !== w))} />{widgetLabel(w)}</label>
        {layout.includes(w) && <div className="flex gap-2">
          <button type="button" className={control} aria-label={tl('Move up', 'Subir') + ' ' + widgetLabel(w)} disabled={layout.indexOf(w) === 0} onClick={() => move(w, -1)}><ArrowUp size={14} aria-hidden="true" /></button>
          <button type="button" className={control} aria-label={tl('Move down', 'Bajar') + ' ' + widgetLabel(w)} disabled={layout.indexOf(w) === layout.length - 1} onClick={() => move(w, 1)}><ArrowDown size={14} aria-hidden="true" /></button>
        </div>}
      </div>)}
      <p className="text-xs text-slate-600">{tl('Layout saved on this device for your account. Customization cannot grant access.', 'Diseño guardado en este dispositivo para tu cuenta. Personalizar no concede permisos.')}</p>
    </section>}
    {wantsSales && <div className="flex flex-wrap items-center justify-between gap-2">
      <label className="flex items-center gap-2 text-sm text-slate-600">{tl('Period', 'Período')}<select className={control} value={period} onChange={e => setPeriod(e.target.value as Period)} aria-label={tl('Command center period', 'Período del centro')}>
        {periods.map(p => <option key={p} value={p}>{periodLabel(p)}</option>)}
      </select></label>
      <span className="text-xs text-slate-600">{formatDate(lang, start)} – {formatDate(lang, end)} · {tl('vs same dates last year', 'vs mismas fechas del año anterior')}</span>
    </div>}
    <div className="grid min-w-0 grid-cols-1 gap-3 lg:grid-cols-2">
      {layout.map(w => {
        if (w === 'sales') return <section key={w} aria-label={widgetLabel(w)} className="lg:col-span-2">
          {!hl ? <Empty loading={sales.loading}>{unavailable}</Empty> : <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
            <Metric label={tl('Net sales', 'Ventas netas')} value={fmt(hl.sales)} note={hl.changePct === null ? tl('No prior baseline', 'Sin base anterior') : (hl.changePct > 0 ? '+' : '') + formatNumber(lang, hl.changePct, { maximumFractionDigits: 1 }) + '% · ' + tl('Last year', 'Año anterior') + ' ' + fmt(hl.priorSales)} to={salesLink()} />
            <Metric label={tl('Prior-year sales', 'Ventas año anterior')} value={fmt(hl.priorSales)} to={salesLink()} />
            <Metric label={tl('Orders', 'Pedidos')} value={formatNumber(lang, hl.orders)} note={tl('Last year', 'Año anterior') + ' ' + formatNumber(lang, hl.priorOrders)} to={salesLink('customer')} />
            <Metric label={tl('Buying customers', 'Clientes compradores')} value={formatNumber(lang, hl.customers)} note={tl('Last year', 'Año anterior') + ' ' + formatNumber(lang, hl.priorCustomers)} to={salesLink('customer')} />
          </div>}
        </section>;
        if (w === 'goals') return <div key={w} className="lg:col-span-2"><GoalScorecard goals={Array.isArray(goals.value?.goals) ? goals.value.goals : null} loading={goals.loading} /></div>;
        if (w === 'trend') return <section key={w} className="min-w-0">
          {points && points.points.length > 1 ? <><SalesTrend {...points} /><Link className="mt-1 inline-flex text-xs text-blue-700" to={salesLink()}>{tl('Drill into sales', 'Ver detalle de ventas')} →</Link></> : <Empty loading={sales.loading}>{data ? tl('Not enough periods to chart.', 'Períodos insuficientes para graficar.') : unavailable}</Empty>}
        </section>;
        if (w === 'breakdown') return <section key={w} className={card}>
          <WidgetHeading title={widgetLabel(w)} to={salesLink(activeGroup)} />
          <label className="flex items-center justify-between gap-2 text-sm text-slate-600">{tl('Group by', 'Agrupar por')}<select className={control} value={activeGroup} onChange={e => setGroup(e.target.value as GroupBy)} aria-label={tl('Sales breakdown', 'Desglose de ventas')}>
            {(['brand', 'customer', 'product', 'rep'] as GroupBy[]).filter(g => g !== 'rep' || data?.rep_field === 'configured').map(g => <option key={g} value={g}>{groupLabel(g)}</option>)}
          </select></label>
          {!data ? <Empty loading={sales.loading}>{unavailable}</Empty> : breakdown.length === 0 ? <Empty>{tl('No matching sales in this period.', 'No hay ventas en este período.')}</Empty> : <div className="mt-3 space-y-3">
            {breakdown.map(row => <Link key={row.key} to={salesLink(activeGroup, row.key)} className="block rounded p-1 hover:bg-slate-50">
              <div className="flex justify-between gap-2 text-sm"><span className="min-w-0 truncate font-medium text-slate-800">{row.label}</span><span className="shrink-0 tabular-nums text-slate-900">{fmt(row.sales)}</span></div>
              <div className="mt-1 h-1.5 rounded-full bg-slate-100"><div aria-hidden="true" className={row.sales < 0 ? 'h-full rounded-full bg-red-600' : 'h-full rounded-full bg-blue-600'} style={{ width: (Math.abs(row.sales) / Math.max(1, ...breakdown.map(r => Math.abs(r.sales))) * 100) + '%' }} /></div>
            </Link>)}
          </div>}
        </section>;
        if (w === 'customers') return <section key={w} className={card}>
          <WidgetHeading title={widgetLabel(w)} to="/accounts" />
          {snap?.accounts && snap.snapshot_stale === false ? <div className="grid grid-cols-2 gap-3">
            <Metric label={tl('At risk', 'En riesgo')} value={formatNumber(lang, snap.accounts.at_risk)} to="/accounts" />
            <Metric label={tl('Dormant', 'Inactivos')} value={formatNumber(lang, snap.accounts.dormant)} to="/accounts" />
          </div> : <Empty loading={snapshot.loading}>{unavailable}</Empty>}
          {snap?.generated_at && <p className="mt-2 text-xs text-slate-600">{tl('Snapshot', 'Instantánea')}: {new Date(snap.generated_at).toLocaleString()}</p>}
        </section>;
        if (w === 'inventory') return <section key={w} className={card}>
          <WidgetHeading title={widgetLabel(w)} to="/inventory" />
          {snap && snap.snapshot_stale === false ? <div className="grid grid-cols-2 gap-3">
            <Metric label={tl('Stock alerts', 'Alertas de stock')} value={formatNumber(lang, snap.inventory_alerts.length)} to="/inventory" />
            <Metric label={tl('Not assessed', 'Sin evaluar')} value={snap.inventory_unassessed == null ? '—' : formatNumber(lang, snap.inventory_unassessed)} to="/inventory" />
          </div> : <Empty loading={snapshot.loading}>{unavailable}</Empty>}
          {snap?.generated_at && <p className="mt-2 text-xs text-slate-600">{tl('Snapshot', 'Instantánea')}: {new Date(snap.generated_at).toLocaleString()}</p>}
        </section>;
        return <section key={w} className={card}><WidgetHeading title={widgetLabel(w)} to="/finance" />
          <label className="flex flex-wrap items-center gap-2 text-xs text-slate-600">
            {tl('Confirm QuickBooks invoice currency', 'Confirma la moneda de las facturas')}
            <select aria-label={tl('Invoice currency', 'Moneda de facturas')} className={control} value={currency} onChange={e => setCurrency(e.target.value)}>
              <option value="">{tl('Select currency', 'Seleccionar moneda')}</option>
              {['USD', 'CAD', 'MXN', 'EUR', 'GBP', 'AUD'].map(code => <option key={code}>{code}</option>)}
            </select>
          </label>
          {currency && (ar ? <div className="my-3 grid grid-cols-2 gap-2">
            <Metric label={tl('Total open AR', 'Cuentas por cobrar')} value={arMoney(ar.total_owed)} to="/insights/receivables" />
            <Metric label={tl('Overdue AR', 'Saldo vencido')} value={arMoney(ar.overdue_total)} to="/insights/receivables" />
            <p className="col-span-2 text-xs text-slate-600">{tl('As of', 'Al')} {ar.as_of} · {tl('Not reconciled to general ledger', 'No conciliado con el libro mayor')}</p>
          </div> : <Empty loading={receivables.loading}>{unavailable}</Empty>)}
          <div className="mt-3 grid grid-cols-1 sm:grid-cols-2 gap-2">
            <Link className={control} to="/insights/receivables">{tl('Receivables & aging', 'Cuentas por cobrar')}</Link>
            <Link className={control} to="/finance/planning">{tl('Cash & margins', 'Efectivo y márgenes')}</Link>
          </div>
        </section>;
      })}
    </div>
    {layout.length === 0 && <Empty>{allowed.length ? tl('Choose widgets in Customize.', 'Elige paneles en Personalizar.') : tl('Use your available reports below. No company-wide numbers are enabled for your role.', 'Consulta los informes disponibles. Tu rol no tiene acceso a cifras globales.')}</Empty>}
    {(library || allowed.length === 0) && <section aria-label={tl('Report library', 'Biblioteca de informes')} className={card + ' space-y-3'}>
      <h2 className="font-semibold">{tl('Report library', 'Biblioteca de informes')}</h2>
      <input className={control + ' w-full'} type="search" placeholder={tl('Search reports', 'Buscar informes')} aria-label={tl('Search reports', 'Buscar informes')} value={query} onChange={e => setQuery(e.target.value)} />
      <div className="grid gap-2 md:grid-cols-2 xl:grid-cols-3">{visibleReports.map(({ meta }) => <Link key={meta.slug} to={'/insights/' + meta.slug} className="rounded-lg border border-slate-200 p-3 hover:border-blue-300"><div className="font-medium text-sm text-slate-900">{meta.title}</div><div className="text-xs text-slate-600">{meta.group} · {meta.description}</div></Link>)}</div>
      {!visibleReports.length && <p className="text-sm text-slate-600">{tl('No matching reports.', 'No hay informes coincidentes.')}</p>}
    </section>}
  </div>;
}
