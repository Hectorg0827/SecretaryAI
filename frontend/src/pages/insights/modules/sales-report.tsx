import { useDig, type Step } from '../../../lib/dig';
import { usePeriod } from '../../../lib/period';
import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { useSearchParams } from 'react-router-dom';
import { ArrowDownRight, ArrowUpRight, ChevronRight, Download, RefreshCw, X } from 'lucide-react';
import { api } from '../../../lib/api';
import { formatCurrency, formatDate, formatNumber, tl, useT, type Lang } from '../../../lib/i18n';
import type { InsightMeta } from '../registry';
import { ErrorState, InsightShell, LoadingState, useInsight, type AdvisoryFields } from '../ui';
import { SalesTrend } from '../SalesTrend';
import {
  BLANK, EMPTY_FILTERS, NO_BRAND, NO_CUSTOMER, NO_REP, OTHER, OTHER_AMOUNTS, PRESET_LABELS, drillGroup, groupRows, highlights, presetRange, rowView,
  toCsv, trend, type Filters, type GroupBy, type Preset, type ReportData, type Row, type View,
} from '../salesReport';

export const meta: InsightMeta = {
  slug: 'sales-report',
  title: 'Sales report',
  description: 'Sales compared with the same dates last year, by customer, brand, rep or product. Click any row to see what is behind it.',
  group: 'Growth',
  // Backend permission view_financials admits owner and manager only.
  roles: ['owner', 'manager'],
};

interface SalesReportResponse extends AdvisoryFields, ReportData {
  rep_field: 'configured' | 'missing' | 'unknown' | 'not_supported';
  brand_edits_available: boolean;
  can_edit_brands: boolean;
  invoice_count: number;
  basis: string;
  quality: {
    invoices_used: number; lines_skipped: number; lines_without_rep: number;
    products_brand_source: { override: number; quickbooks: number; none: number };
  };
}

const GROUPS: GroupBy[] = ['customer', 'brand', 'rep', 'product'];
const VIEWS: View[] = ['all', 'growing', 'down', 'new', 'stopped'];
const FIRST_ROWS = 25;

const money = (lang: Lang, n: number) => formatCurrency(lang, n, 'USD', { maximumFractionDigits: 0 });
const signed = (lang: Lang, n: number) => `${n > 0 ? '+' : ''}${money(lang, n)}`;

const groupName = (g: GroupBy) => ({
  customer: tl('Customer', 'Cliente'), brand: tl('Brand', 'Marca'),
  rep: tl('Rep', 'Vendedor'), product: tl('Product', 'Producto'),
}[g]);
const presetName = (p: Preset) => tl(PRESET_LABELS[p], {
  mtd: 'Este mes', last_month: 'Mes pasado', qtd: 'Este trimestre', last_quarter: 'Trimestre pasado',
  ytd: 'Este año', last_12m: 'Últimos 12 meses', custom: 'Otras fechas',
}[p]);
const viewName = (v: View) => ({
  all: tl('All', 'Todos'), growing: tl('Growing', 'Suben'), down: tl('Down', 'Bajan'),
  new: tl('New', 'Nuevos'), stopped: tl('No sales now', 'Sin ventas ahora'),
}[v]);
const rowName = (label: string) => (label === NO_BRAND ? tl(NO_BRAND, 'Sin marca')
  : label === NO_REP ? tl(NO_REP, 'Factura sin vendedor')
    : label === NO_CUSTOMER ? tl(NO_CUSTOMER, 'Venta sin cliente')
      : label === OTHER_AMOUNTS ? tl(OTHER_AMOUNTS, 'Descuentos, flete y otros') : label);

function Change({ value, pct, fresh }: { value: number; pct: number | null; fresh?: boolean }) {
  const { lang } = useT();
  if (value === 0) return <span className="text-slate-600">{tl('no change', 'sin cambio')}</span>;
  const up = value > 0;
  const Icon = up ? ArrowUpRight : ArrowDownRight;
  const text = pct === null ? (fresh ? tl('new', 'nuevo') : '—') : `${up ? '+' : ''}${formatNumber(lang, pct, { maximumFractionDigits: 1 })}%`;
  return (
    <span className={`inline-flex items-baseline gap-0.5 whitespace-nowrap font-semibold ${up ? 'text-emerald-700' : 'text-red-700'}`}>
      <Icon size={13} className="self-center" aria-hidden="true" />{text}
    </span>
  );
}

function Figure({ label, now, before, format }: {
  label: string; now: number | null; before: number | null; format: (n: number) => string;
}) {
  return (
    <div>
      <div className="text-xs text-slate-600">{label}</div>
      <div className="mt-0.5 text-lg font-semibold text-slate-900">{now === null ? '—' : format(now)}</div>
      <div className="text-xs text-slate-600">{tl('Last year', 'Año pasado')} {before === null ? '—' : format(before)}</div>
    </div>
  );
}

function RepFieldNotice({ status }: { status: SalesReportResponse['rep_field'] }) {
  if (status === 'configured') return null;
  const box = 'rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900';
  if (status === 'not_supported') {
    return <p role="note" className={box}>
      {tl('The rep on the invoice is not read from QuickBooks Desktop yet, so each sale counts for the rep its customer is assigned to.', 'El vendedor de la factura aún no se lee de QuickBooks Desktop, así que cada venta cuenta para el vendedor asignado al cliente.')}
    </p>;
  }
  return (
    <div role="note" className={`${box} space-y-1`}>
      <div className="font-semibold">
        {status === 'missing'
          ? tl('Your QuickBooks invoices have no “Sales Rep” field yet, so each sale counts for the rep its customer is assigned to in Lion BI.',
            'Sus facturas de QuickBooks aún no tienen el campo “Sales Rep”, así que cada venta cuenta para el vendedor asignado al cliente en Lion BI.')
          : tl('Lion BI could not confirm a “Sales Rep” field in QuickBooks.', 'Lion BI no pudo confirmar el campo “Sales Rep” en QuickBooks.')}
      </div>
      <div>{tl('To set it up once in QuickBooks: Gear → Account and settings → Sales → Custom fields → Add field. Name it Sales Rep, turn it on for Invoices, and save. Then fill it in on new invoices.',
        'Para activarlo una sola vez en QuickBooks: Engranaje → Cuenta y configuración → Ventas → Campos personalizados → Agregar campo. Nómbrelo Sales Rep, actívelo para Facturas y guarde. Luego llénelo en las facturas nuevas.')}</div>
    </div>
  );
}

/** The biggest move in each direction, each one a way in. */
function Mover({ row, onOpen, children }: { row: Row | undefined; onOpen: (row: Row) => void; children: ReactNode }) {
  const { lang } = useT();
  if (!row) return null;
  return (
    <button type="button" onClick={() => onOpen(row)}
      className="group flex w-full items-center justify-between gap-3 py-2 text-left text-sm">
      <span className="min-w-0"><span className="block text-xs text-slate-600">{children}</span>
        <span className="block truncate font-medium text-slate-900 group-hover:underline">{rowName(row.label)}</span></span>
      <span className={`whitespace-nowrap font-semibold ${row.change >= 0 ? 'text-emerald-700' : 'text-red-700'}`}>{signed(lang, row.change)}</span>
    </button>
  );
}

function BrandEditor({ data, onSaved }: { data: SalesReportResponse; onSaved: () => void }) {
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [onlyMissing, setOnlyMissing] = useState(true);
  const products = data.products
    .filter((p) => p.id !== OTHER && (!onlyMissing || !p.brand))
    .sort((a, b) => a.name.localeCompare(b.name));

  const save = async (id: string, brand: string | null) => {
    setSaving(id); setMessage(null);
    try {
      await api.put('/api/insights/sales-report/brands', { item_id: id, brand });
      setDrafts((d) => { const next = { ...d }; delete next[id]; return next; });
      onSaved();
    } catch {
      setMessage(tl('That brand could not be saved. Nothing changed; try again.', 'No se pudo guardar la marca. Nada cambió; intente de nuevo.'));
    } finally { setSaving(null); }
  };

  return (
    <details className="rounded-xl border border-slate-200 bg-white p-3">
      <summary className="cursor-pointer text-sm font-semibold text-slate-800">
        {tl('Edit product brands', 'Editar marcas de productos')} ({data.quality.products_brand_source.none} {tl('without a brand', 'sin marca')})
      </summary>
      <p className="text-xs text-slate-500 mt-2">
        {tl('Brands fill in automatically from the product’s QuickBooks category or parent item. Set one here to correct it.',
          'Las marcas se llenan solas con la categoría o el artículo principal de QuickBooks. Corríjalas aquí.')}
      </p>
      <label className="mt-2 flex items-center gap-2 text-xs text-slate-600">
        <input type="checkbox" checked={onlyMissing} onChange={(e) => setOnlyMissing(e.target.checked)} />
        {tl('Show only products without a brand', 'Mostrar solo productos sin marca')}
      </label>
      {message && <p role="alert" className="mt-2 text-xs text-red-700">{message}</p>}
      <div className="mt-2 max-h-80 overflow-y-auto divide-y divide-slate-100">
        {products.length === 0 && <div className="py-2 text-xs text-slate-500">{tl('Every product has a brand.', 'Todos los productos tienen marca.')}</div>}
        {products.map((p) => (
          <div key={p.id} className="flex flex-wrap items-center gap-2 py-1.5 text-sm">
            <span className="flex-1 min-w-[10rem] text-slate-700">{p.name}{p.sku ? ` (${p.sku})` : ''}</span>
            <input
              aria-label={`${tl('Brand for', 'Marca de')} ${p.name}`}
              className="w-44 rounded border border-slate-300 px-2 py-1 text-sm"
              placeholder={p.auto_brand ?? tl('Brand', 'Marca')}
              value={drafts[p.id] ?? (p.brand_source === 'override' ? p.brand : '')}
              onChange={(e) => setDrafts((d) => ({ ...d, [p.id]: e.target.value }))}
            />
            <button type="button" disabled={saving === p.id || !(drafts[p.id] ?? '').trim()}
              onClick={() => save(p.id, (drafts[p.id] ?? '').trim())}
              className="rounded border border-slate-300 px-2 py-1 text-xs font-semibold disabled:opacity-50">
              {saving === p.id ? tl('Saving…', 'Guardando…') : tl('Save', 'Guardar')}
            </button>
            {p.brand_source === 'override' && (
              <button type="button" disabled={saving === p.id} onClick={() => save(p.id, null)}
                className="text-xs text-slate-500 underline">{tl('Use QuickBooks', 'Usar QuickBooks')}</button>
            )}
          </div>
        ))}
      </div>
    </details>
  );
}

const control = 'rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-800';

export default function SalesReport() {
  const { lang } = useT();
  // The whole view lives in the address, so Back undoes a click and a bookmark reopens it.
  const [params, setParams] = useSearchParams();
  const pick = <T extends string>(key: string, allowed: readonly T[], fallback: T): T =>
    (allowed.includes(params.get(key) as T) ? params.get(key) as T : fallback);
  const [shared, share] = usePeriod('ytd', [...Object.keys(PRESET_LABELS) as Preset[], 'last_year', '30d', '90d']);
  // A period this report does not name is shown by its dates.
  const preset: Preset = params.has('period') ? pick('period', Object.keys(PRESET_LABELS) as Preset[], 'ytd')
    : shared.id in PRESET_LABELS ? shared.id as Preset : 'custom';
  const group = pick('by', GROUPS, 'customer');
  const view = pick('show', VIEWS, 'all');
  const customer = params.get('customer') ?? '';
  const brand = params.get('brand') ?? '';
  const rep = params.get('rep') ?? '';
  const product = params.get('product') ?? '';
  const filters = useMemo<Filters>(() => ({ ...EMPTY_FILTERS, customer, brand, rep, product }), [customer, brand, rep, product]);

  const change = (next: Record<string, string | null>, replace = false) => setParams((old) => {
    const out = new URLSearchParams(old);
    for (const [key, value] of Object.entries(next)) {
      if (value) out.set(key, value); else out.delete(key);
    }
    return out;
  }, { replace });

  const [search, setSearch] = useState('');
  const [volume, setVolume] = useState(false);
  const [showAll, setShowAll] = useState(false);
  const [sort, setSort] = useState<{ col: keyof Row; desc: boolean }>({ col: 'sales', desc: true });
  // One-shot: bypass the server's 5-minute cache for the next load only.
  const [forceRefresh, setForceRefresh] = useState(false);

  const fallback = presetRange('mtd');
  const [start, end] = preset === 'custom'
    ? [params.get('from') ?? shared.start ?? fallback[0], params.get('to') ?? shared.end ?? fallback[1]] : presetRange(preset);
  const validDates = Boolean(start && end && start <= end);
  const path = validDates
    ? `/api/insights/sales-report?start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}${forceRefresh ? '&refresh=true' : ''}`
    : null;
  const { data, error, loading, reload } = useInsight<SalesReportResponse>(path);
  useEffect(() => {
    // The fresh result is now cached server-side; later loads can use it.
    if (forceRefresh && !loading && (data || error)) setForceRefresh(false);
  }, [forceRefresh, loading, data, error]);

  const found = useMemo(() => (data ? groupRows(data, group, { ...filters, search }) : []), [data, group, filters, search]);
  const counts = useMemo(() => {
    const out: Record<View, number> = { all: found.length, growing: 0, down: 0, new: 0, stopped: 0 };
    for (const row of found) { const v = rowView(row); if (v) out[v] += 1; }
    return out;
  }, [found]);
  const rows = useMemo(() => {
    const dir = sort.desc ? -1 : 1;
    return found.filter((r) => view === 'all' || rowView(r) === view).sort((a, b) => {
      const x = a[sort.col]; const y = b[sort.col];
      if (typeof x === 'string' && typeof y === 'string') return x.localeCompare(y) * dir;
      return ((x as number ?? -Infinity) - (y as number ?? -Infinity)) * dir;
    });
  }, [found, view, sort]);
  const hl = useMemo(() => (data ? highlights(data, filters) : null), [data, filters]);
  const overTime = useMemo(() => (data ? trend(data, filters) : null), [data, filters]);

  const options = useMemo(() => {
    const byName = (a: { label: string }, b: { label: string }) => a.label.localeCompare(b.label);
    return {
      customer: (data?.customers ?? []).map((c) => ({ value: c.id, label: c.name })).sort(byName),
      brand: [
        ...[...new Set((data?.products ?? []).filter((p) => p.id !== OTHER).map((p) => p.brand))]
          .map((b) => ({ value: b || BLANK, label: b || NO_BRAND })).sort(byName),
        ...(data?.products.some((p) => p.id === OTHER) ? [{ value: OTHER, label: OTHER_AMOUNTS }] : []),
      ],
      rep: (data?.reps ?? []).map((r) => ({ value: r || BLANK, label: r || NO_REP })).sort(byName),
      product: (data?.products ?? []).map((p) => ({ value: p.id, label: p.id === OTHER ? OTHER_AMOUNTS : p.name })).sort(byName),
    };
  }, [data]);

  const active = GROUPS.filter((g) => filters[g]);
  const labelOf = (g: GroupBy) => rowName(options[g].find((o) => o.value === filters[g])?.label ?? filters[g]);
  const next = drillGroup(group, filters);
  // Below the last level of this report are the invoices themselves.
  const { open: dig } = useDig();
  const step = (g: GroupBy, key: string): Step => (key === BLANK ? { kind: g === 'customer' ? 'account' : g === 'product' ? 'item' : g, key: '' }
    : g === 'customer' ? { kind: 'account', key } : g === 'product' ? { kind: 'item', key } : g === 'rep' ? { kind: 'rep', key: `name=${key}` } : key === OTHER ? { kind: 'item', key } : { kind: 'brand', key });
  const invoices = (row?: Row) => dig({ start, end, by: 'document',
    steps: [...GROUPS.filter((g) => filters[g] && !(row && g === group)).map((g) => step(g, filters[g])), ...(row ? [step(group, row.key || BLANK)] : [])] });
  const open = (g: GroupBy, row: Row) => {
    setSearch(''); setShowAll(false);
    change({ [g]: row.key || BLANK, by: drillGroup(g, filters) ?? group, show: null });
  };

  // Add whole cents, so the total is exact.
  const sum = (key: 'sales' | 'priorSales') => rows.reduce((t, r) => t + Math.round(r[key] * 100), 0) / 100;
  const total = sum('sales'); const priorTotal = sum('priorSales');
  const totalChange = Math.round((total - priorTotal) * 100) / 100;
  const shown = showAll ? rows : rows.slice(0, FIRST_ROWS);

  const exportCsv = () => {
    const blob = new Blob([toCsv(rows, groupName(group))], { type: 'text/csv;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = `sales-by-${group}-${start}-to-${end}.csv`; a.click();
    URL.revokeObjectURL(url);
  };

  const header = (col: keyof Row, label: string, extra = 'text-right') => (
    <th scope="col" className={`px-2 py-2 sm:px-3 font-medium ${extra}`}
      aria-sort={sort.col === col ? (sort.desc ? 'descending' : 'ascending') : undefined}>
      <button type="button" className="min-h-6 whitespace-nowrap hover:underline"
        onClick={() => setSort((s) => ({ col, desc: s.col === col ? !s.desc : col !== 'label' }))}>
        {label}{sort.col === col ? (sort.desc ? ' ↓' : ' ↑') : ''}
      </button>
    </th>
  );
  const day = (value: string) => formatDate(lang, value);

  return (
    <InsightShell title={tl(meta.title, 'Informe de ventas')}
      description={tl('Compared with the same dates last year. Click any row to see what is behind it.',
        'Comparado con las mismas fechas del año pasado. Haga clic en una fila para ver el detalle.')}>
      <div className="flex flex-wrap items-center gap-2">
        <select aria-label={tl('Period', 'Período')} value={preset} className={`${control} font-medium`}
          onChange={(e) => {
            const id = e.target.value as Preset;
            const [from, to] = id === 'custom' ? [start, end] : presetRange(id);
            share({ id, start: from, end: to });
          }}>
          {(Object.keys(PRESET_LABELS) as Preset[]).map((p) => <option key={p} value={p}>{presetName(p)}</option>)}
        </select>
        {preset === 'custom' && <>
          <input type="date" aria-label={tl('Start date', 'Fecha inicial')} value={start} className={control}
            onChange={(e) => share({ id: 'custom', ...{ start: e.target.value, end } })} />
          <span className="text-sm text-slate-600">{tl('to', 'a')}</span>
          <input type="date" aria-label={tl('End date', 'Fecha final')} value={end} className={control}
            onChange={(e) => share({ id: 'custom', ...{ start, end: e.target.value } })} />
        </>}
        {active.map((g) => (
          <button key={g} type="button" onClick={() => change({ [g]: null })}
            aria-label={`${tl('Remove filter', 'Quitar filtro')}: ${groupName(g)} ${labelOf(g)}`}
            className="inline-flex max-w-full items-center gap-1.5 rounded-lg border border-blue-200 bg-blue-50 px-2.5 py-1.5 text-sm text-slate-900">
            <span className="truncate">{groupName(g)}: <b className="font-semibold">{labelOf(g)}</b></span><X size={14} aria-hidden="true" />
          </button>
        ))}
        {data && <details className="relative" key={params.toString()}>
          <summary className={`${control} cursor-pointer list-none`}>{tl('Add filter', 'Agregar filtro')}</summary>
          <div className="absolute left-0 z-10 mt-1 w-64 space-y-2 rounded-lg border border-slate-200 bg-white p-3 shadow-lg">
            {GROUPS.map((g) => (
              <label key={g} className="block text-xs text-slate-600">{groupName(g)}
                <select aria-label={groupName(g)} value={filters[g]} className={`${control} mt-0.5 w-full`}
                  onChange={(e) => change({ [g]: e.target.value || null })}>
                  <option value="">{tl('All', 'Todos')}</option>
                  {options[g].map((o) => <option key={o.value} value={o.value}>{rowName(o.label)}</option>)}
                </select>
              </label>
            ))}
          </div>
        </details>}
        {active.length > 1 && <button type="button" onClick={() => change({ customer: null, brand: null, rep: null, product: null })}
          className="min-h-6 text-sm text-slate-600 underline">{tl('Clear all', 'Quitar todos')}</button>}
      </div>

      {!validDates && <p role="alert" className="text-sm text-red-700">
        {tl('The start date must come before the end date.', 'La fecha inicial debe ser anterior a la fecha final.')}</p>}
      {loading && <LoadingState label={tl('Reading two years of sales from QuickBooks…', 'Leyendo dos años de ventas de QuickBooks…')} />}
      {error && <ErrorState message={error} onRetry={reload} />}

      {data && hl && validDates && !loading && (
        <>
          <section aria-label={tl('Summary', 'Resumen')} className="grid gap-6 rounded-xl border border-slate-200 bg-white p-5 lg:grid-cols-[1fr_18rem]">
            <div className="min-w-0">
              <div className="text-sm text-slate-600">{tl('Sales', 'Ventas')}, {day(data.period.start)} – {day(data.period.end)}</div>
              <div className="mt-1 flex flex-wrap items-baseline gap-x-3 gap-y-1">
                <button type="button" className="text-3xl font-semibold text-slate-900 hover:underline" aria-label={`${money(lang, hl.sales)}: ${tl('see invoices', 'ver facturas')}`} onClick={() => invoices()}>{money(lang, hl.sales)}</button>
                <span className="text-sm text-slate-600">
                  <Change value={hl.sales - hl.priorSales} pct={hl.changePct} />{' '}
                  {tl('from', 'desde')} {money(lang, hl.priorSales)} {tl('last year', 'el año pasado')}
                </span>
              </div>
              <div className="mt-5 grid grid-cols-2 gap-4 sm:grid-cols-3">
                <Figure label={tl('Orders', 'Pedidos')} now={hl.orders} before={hl.priorOrders} format={(n) => formatNumber(lang, n)} />
                {!filters.customer && <Figure label={tl('Buying customers', 'Clientes que compran')} now={hl.customers} before={hl.priorCustomers} format={(n) => formatNumber(lang, n)} />}
                <Figure label={tl('Average order', 'Pedido promedio')} now={hl.avgOrder} before={hl.priorAvgOrder} format={(n) => money(lang, n)} />
              </div>
            </div>
            {!filters.customer && (hl.topDecliners.length > 0 || hl.topGrowers.length > 0) && <div className="divide-y divide-slate-200">
              <Mover row={hl.topDecliners[0]} onOpen={(r) => open('customer', r)}>{tl('Customer down the most', 'Cliente que más bajó')}</Mover>
              <Mover row={hl.topGrowers[0]} onOpen={(r) => open('customer', r)}>{tl('Customer up the most', 'Cliente que más subió')}</Mover>
              {hl.lostCustomers.length > 0 && <button type="button"
                onClick={() => { setSearch(''); setSort({ col: 'priorSales', desc: true }); change({ by: 'customer', show: 'stopped' }); }}
                className="w-full py-2 text-left text-sm font-medium text-blue-700 hover:underline">
                {hl.lostCustomers.length} {tl('bought last year but not in these dates', 'compraron el año pasado pero no en estas fechas')}
              </button>}
            </div>}
          </section>

          {overTime && <SalesTrend unit={overTime.unit} points={overTime.points} />}

          <section aria-label={tl('Breakdown', 'Detalle')} className="space-y-3">
            <div className="flex flex-wrap items-center gap-2">
              <div role="group" aria-label={tl('Group by', 'Agrupar por')} className="flex overflow-hidden rounded-lg border border-slate-300">
                {GROUPS.map((g) => (
                  <button key={g} type="button" aria-pressed={group === g} onClick={() => { setShowAll(false); change({ by: g, show: null }); }}
                    className={`px-3 py-1.5 text-sm ${group === g ? 'bg-blue-600 font-medium text-white' : 'bg-white text-slate-700'}`}>
                    {groupName(g)}
                  </button>
                ))}
              </div>
              <input aria-label={tl('Search rows', 'Buscar filas')} value={search} onChange={(e) => setSearch(e.target.value)}
                className={`${control} w-40`} placeholder={tl('Search', 'Buscar')} />
              <button type="button" aria-pressed={volume}
                className={control}
                onClick={() => {
                  setVolume(!volume);
                  setSort({ col: volume ? 'sales' : 'qty', desc: true });
                }}>
                {tl('Compare quantities', 'Comparar cantidades')}
              </button>
              <button type="button" onClick={exportCsv} disabled={rows.length === 0}
                className={`${control} ml-auto inline-flex items-center gap-1.5 disabled:opacity-50`}>
                <Download size={14} aria-hidden="true" /> {tl('Download', 'Descargar')}
              </button>
            </div>
            <div role="group" aria-label={tl('Show', 'Mostrar')} className="flex flex-wrap gap-x-4 gap-y-1 text-sm">
              {VIEWS.filter((v) => v === 'all' || v === view || counts[v] > 0).map((v) => (
                <button key={v} type="button" aria-pressed={view === v} onClick={() => { setShowAll(false); change({ show: v === 'all' ? null : v }); }}
                  className={`min-h-7 border-b-2 ${view === v ? 'border-blue-600 font-semibold text-slate-900' : 'border-transparent text-slate-600'}`}>
                  {viewName(v)} {counts[v]}
                </button>
              ))}
            </div>
            {(group === 'rep' || filters.rep) && <RepFieldNotice status={data.rep_field} />}

            {volume && <p className="text-xs text-slate-600">
              {tl('QuickBooks quantities may mix units. Sales filters still apply. Buyers are distinct customers with orders this period.',
                'Las cantidades de QuickBooks pueden mezclar unidades. Se mantienen los filtros de ventas. Se cuenta una vez a cada cliente con pedidos del período.')}
            </p>}
            <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
              <table className="w-full min-w-0! text-sm">
                <thead className="border-b border-slate-200 text-xs text-slate-600">
                  <tr>
                    {header('label', groupName(group), 'text-left')}
                    {volume ? <>
                      {header('qty', tl('Qty', 'Cant.'))}
                      {header('priorQty', tl('Last year', 'Año ant.'))}
                      {header('qtyChange', tl('Change', 'Cambio'))}
                      {header('buyers', tl('Buyers', 'Clientes'))}
                    </> : <>
                      {header('sales', tl('Sales', 'Ventas'))}
                      {header('priorSales', tl('Last year', 'Año pasado'), 'hidden text-right sm:table-cell')}
                      {header('change', tl('Change', 'Cambio'))}
                      {header('changePct', '%', 'hidden text-right sm:table-cell')}
                      {header('qty', tl('Quantity', 'Cantidad'), 'hidden text-right lg:table-cell')}
                      {header('orders', tl('Orders', 'Pedidos'), 'hidden text-right lg:table-cell')}
                    </>}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {rows.length === 0 && (
                    <tr><td colSpan={volume ? 5 : 7} className="px-3 py-6 text-center text-sm text-slate-600">{tl('No sales match.', 'No hay ventas que coincidan.')}</td></tr>
                  )}
                  {shown.map((r) => (
                    <tr key={r.key} className="hover:bg-slate-50">
                      <td className="whitespace-normal! px-2 py-2 text-slate-900 sm:px-3">
                        {next ? <button type="button" onClick={() => open(group, r)}
                          className="inline-flex min-h-6 items-center gap-1 whitespace-normal! text-left font-medium hover:underline"
                          aria-label={`${rowName(r.label)}: ${tl('see by', 'ver por')} ${groupName(next).toLowerCase()}`}>
                          {rowName(r.label)}<ChevronRight size={14} className="shrink-0 text-slate-500" aria-hidden="true" />
                        </button> : <button type="button" onClick={() => invoices(r)} aria-label={`${rowName(r.label)}: ${tl('see invoices', 'ver facturas')}`}
                          className="inline-flex min-h-6 items-center gap-1 whitespace-normal! text-left font-medium hover:underline">
                          {rowName(r.label)}<ChevronRight size={14} className="shrink-0 text-slate-500" aria-hidden="true" /></button>}
                      </td>
                      {volume ? <>
                        {(['qty', 'priorQty', 'qtyChange', 'buyers'] as const).map(col => (
                          <td key={col} className="px-2 py-2 text-right tabular-nums sm:px-3">
                            {formatNumber(lang, r[col], { maximumFractionDigits: 2 })}
                          </td>
                        ))}
                      </> : <>
                        <td className="px-2 py-2 sm:px-3 text-right font-medium tabular-nums text-slate-900"><button type="button" className="min-h-6 text-blue-700 hover:underline" aria-label={`${rowName(r.label)}, ${money(lang, r.sales)}: ${tl('see invoices', 'ver facturas')}`} onClick={() => invoices(r)}>{money(lang, r.sales)}</button></td>
                        <td className="hidden px-2 py-2 sm:px-3 text-right tabular-nums text-slate-600 sm:table-cell">{money(lang, r.priorSales)}</td>
                        <td className={`px-2 py-2 sm:px-3 text-right tabular-nums ${r.change === 0 ? 'text-slate-600' : r.change > 0 ? 'text-emerald-700' : 'text-red-700'}`}>{signed(lang, r.change)}</td>
                        <td className="hidden px-2 py-2 sm:px-3 text-right sm:table-cell"><Change value={r.change} pct={r.changePct} fresh={rowView(r) === 'new'} /></td>
                        <td className="hidden px-2 py-2 sm:px-3 text-right tabular-nums text-slate-600 lg:table-cell">{formatNumber(lang, r.qty)}</td>
                        <td className="hidden px-2 py-2 sm:px-3 text-right tabular-nums text-slate-600 lg:table-cell">{formatNumber(lang, r.orders)}</td>
                      </>}
                    </tr>
                  ))}
                </tbody>
                {rows.length > 0 && (
                  <tfoot className="border-t border-slate-200 font-semibold text-slate-900">
                    <tr>
                      <td className="px-2 py-2 sm:px-3">{tl('Total of', 'Total de')} {formatNumber(lang, rows.length)}</td>
                      <td className="px-2 py-2 sm:px-3 text-right tabular-nums">{money(lang, total)}</td>
                      <td className="hidden px-2 py-2 sm:px-3 text-right tabular-nums sm:table-cell">{money(lang, priorTotal)}</td>
                      <td className="px-2 py-2 sm:px-3 text-right tabular-nums">{signed(lang, totalChange)}</td>
                      <td className="hidden px-2 py-2 sm:px-3 text-right sm:table-cell"><Change value={totalChange} pct={priorTotal ? (totalChange / Math.abs(priorTotal)) * 100 : null} /></td>
                      <td className="hidden lg:table-cell" /><td className="hidden lg:table-cell" />
                    </tr>
                  </tfoot>
                )}
              </table>
            </div>
            {rows.length > FIRST_ROWS && <button type="button" onClick={() => setShowAll((v) => !v)} className="min-h-6 text-sm font-medium text-blue-700 hover:underline">
              {showAll ? tl('Show fewer', 'Mostrar menos') : `${tl('Show all', 'Mostrar los')} ${formatNumber(lang, rows.length)}`}
            </button>}
          </section>

          {data.can_edit_brands && <BrandEditor data={data} onSaved={reload} />}

          <div className="space-y-1 text-xs text-slate-600">
            <p>{tl('Sales are invoices and sales receipts, minus credits, refunds and discounts, before sales tax: the same as on your dashboard. The download includes cents.',
              'Las ventas son facturas y recibos de venta, menos créditos, reembolsos y descuentos, antes de impuestos: lo mismo que en su panel. La descarga incluye centavos.')}</p>
            <p>
              {formatNumber(lang, data.quality.invoices_used)} {tl('QuickBooks sales read. Nothing was changed.', 'ventas de QuickBooks leídas. No se cambió nada.')}
              {data.quality.lines_skipped > 0 && <> {formatNumber(lang, data.quality.lines_skipped)} {tl('lines name no product; their amounts are under “Discounts, freight and other”.', 'líneas no indican producto; sus montos están en “Descuentos, flete y otros”.')}</>}{' '}
              <button type="button" onClick={() => setForceRefresh(true)} disabled={forceRefresh}
                className="inline-flex min-h-6 items-center gap-1 text-slate-700 underline"><RefreshCw size={12} aria-hidden="true" /> {tl('Read again', 'Leer de nuevo')}</button>
            </p>
            {!data.brand_edits_available && <p>{tl('Brands come from QuickBooks categories; editing them here is not set up yet.', 'Las marcas vienen de las categorías de QuickBooks; aún no se pueden editar aquí.')}</p>}
          </div>
        </>
      )}
    </InsightShell>
  );
}
