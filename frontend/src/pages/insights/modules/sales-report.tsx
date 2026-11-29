import { useEffect, useMemo, useState } from 'react';
import { ArrowDownRight, ArrowUpRight, Download, RefreshCw } from 'lucide-react';
import { api } from '../../../lib/api';
import type { InsightMeta } from '../registry';
import {
  AdvisoryNotice, ErrorState, InsightShell, LoadingState, useInsight, type AdvisoryFields,
} from '../ui';
import {
  EMPTY_FILTERS, NO_BRAND, NO_REP, PRESET_LABELS, groupRows, highlights, presetRange, toCsv,
  type Filters, type GroupBy, type Preset, type ReportData, type Row,
} from '../salesReport';

export const meta: InsightMeta = {
  slug: 'sales-report',
  title: 'Sales report vs last year',
  description: 'Sales compared with the same period last year, by customer, brand, rep or product, with quick filters and highlights.',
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

const money = (n: number) => n.toLocaleString(undefined, { style: 'currency', currency: 'USD', maximumFractionDigits: 0 });
const money2 = (n: number) => n.toLocaleString(undefined, { style: 'currency', currency: 'USD' });
const pctText = (p: number | null) => (p === null ? 'new' : `${p >= 0 ? '+' : ''}${p.toFixed(1)}%`);

function Change({ value, pct }: { value: number; pct: number | null }) {
  const up = value >= 0;
  const Icon = up ? ArrowUpRight : ArrowDownRight;
  return (
    <span className={`inline-flex items-center gap-0.5 font-semibold ${up ? 'text-emerald-700' : 'text-red-700'}`}>
      <Icon size={13} />{pctText(pct)}
    </span>
  );
}

function Kpi({ label, now, before, format }: {
  label: string; now: number | null; before: number | null; format: (n: number) => string;
}) {
  const p = now !== null && before ? ((now - before) / Math.abs(before)) * 100 : null;
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-3">
      <div className="text-xs font-semibold uppercase tracking-wide text-slate-500">{label}</div>
      <div className="text-xl font-bold text-slate-900 mt-1">{now === null ? '—' : format(now)}</div>
      <div className="text-xs text-slate-500 mt-0.5">
        Last year {before === null ? '—' : format(before)}
        {now !== null && before !== null && <> · <Change value={now - before} pct={p} /></>}
      </div>
    </div>
  );
}

function MiniList({ title, rows, empty }: { title: string; rows: Row[]; empty: string }) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-3">
      <div className="text-xs font-semibold uppercase tracking-wide text-slate-500 mb-1">{title}</div>
      {rows.length === 0 ? <div className="text-xs text-slate-400">{empty}</div> : (
        <ul className="space-y-0.5">
          {rows.map((r) => (
            <li key={r.key} className="flex justify-between gap-2 text-sm">
              <span className="truncate text-slate-700">{r.label}</span>
              <span className={r.change >= 0 ? 'text-emerald-700' : 'text-red-700'}>
                {r.change >= 0 ? '+' : ''}{money(r.change)}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function RepFieldNotice({ status }: { status: SalesReportResponse['rep_field'] }) {
  if (status === 'configured') return null;
  if (status === 'not_supported') {
    return <p role="note" className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900">
      Rep breakdown is not available for QuickBooks Desktop yet; sales show as “{NO_REP}”.
    </p>;
  }
  return (
    <div role="note" className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-900 space-y-1">
      <div className="font-semibold">
        {status === 'missing'
          ? 'QuickBooks has no “Sales Rep” field on invoices yet, so sales show as “' + NO_REP + '”.'
          : 'Lion BI could not confirm a “Sales Rep” field in QuickBooks.'}
      </div>
      <div>One-time setup in QuickBooks: ⚙ Gear → Account and settings → Sales → Custom fields → Add field →
        name it <b>Sales Rep</b>, turn it on for <b>Invoices</b>, and save. Then fill it in on new invoices.</div>
    </div>
  );
}

function BrandEditor({ data, onSaved }: { data: SalesReportResponse; onSaved: () => void }) {
  const [drafts, setDrafts] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [onlyMissing, setOnlyMissing] = useState(true);
  const products = data.products
    .filter((p) => !onlyMissing || !p.brand)
    .sort((a, b) => a.name.localeCompare(b.name));

  const save = async (id: string, brand: string | null) => {
    setSaving(id); setMessage(null);
    try {
      await api.put('/api/insights/sales-report/brands', { item_id: id, brand });
      setDrafts((d) => { const next = { ...d }; delete next[id]; return next; });
      onSaved();
    } catch {
      setMessage('That brand could not be saved. Nothing changed; try again.');
    } finally { setSaving(null); }
  };

  return (
    <details className="rounded-xl border border-slate-200 bg-white p-3">
      <summary className="cursor-pointer text-sm font-semibold text-slate-800">
        Edit product brands ({data.quality.products_brand_source.none} without a brand)
      </summary>
      <p className="text-xs text-slate-500 mt-2">
        Brands fill in automatically from the product’s QuickBooks category or parent item. Set one here to correct it.
      </p>
      <label className="mt-2 flex items-center gap-2 text-xs text-slate-600">
        <input type="checkbox" checked={onlyMissing} onChange={(e) => setOnlyMissing(e.target.checked)} />
        Show only products without a brand
      </label>
      {message && <p role="alert" className="mt-2 text-xs text-red-700">{message}</p>}
      <div className="mt-2 max-h-80 overflow-y-auto divide-y divide-slate-100">
        {products.length === 0 && <div className="py-2 text-xs text-slate-400">Every product has a brand.</div>}
        {products.map((p) => (
          <div key={p.id} className="flex flex-wrap items-center gap-2 py-1.5 text-sm">
            <span className="flex-1 min-w-[10rem] text-slate-700">{p.name}{p.sku ? ` (${p.sku})` : ''}</span>
            <input
              aria-label={`Brand for ${p.name}`}
              className="w-44 rounded border border-slate-300 px-2 py-1 text-sm"
              placeholder={p.auto_brand ?? 'Brand'}
              value={drafts[p.id] ?? (p.brand_source === 'override' ? p.brand : '')}
              onChange={(e) => setDrafts((d) => ({ ...d, [p.id]: e.target.value }))}
            />
            <button type="button" disabled={saving === p.id || !(drafts[p.id] ?? '').trim()}
              onClick={() => save(p.id, (drafts[p.id] ?? '').trim())}
              className="rounded border border-slate-300 px-2 py-1 text-xs font-semibold disabled:opacity-50">
              {saving === p.id ? 'Saving…' : 'Save'}
            </button>
            {p.brand_source === 'override' && (
              <button type="button" disabled={saving === p.id} onClick={() => save(p.id, null)}
                className="text-xs text-slate-500 underline">Use QuickBooks</button>
            )}
          </div>
        ))}
      </div>
    </details>
  );
}

const GROUPS: { id: GroupBy; label: string }[] = [
  { id: 'customer', label: 'Customer' }, { id: 'brand', label: 'Brand' },
  { id: 'rep', label: 'Rep' }, { id: 'product', label: 'Product' },
];

export default function SalesReport() {
  const [preset, setPreset] = useState<Preset>('ytd');
  const [custom, setCustom] = useState<[string, string]>(() => presetRange('mtd'));
  const [group, setGroup] = useState<GroupBy>('customer');
  const [filters, setFilters] = useState<Filters>(EMPTY_FILTERS);
  const [sort, setSort] = useState<{ col: keyof Row; desc: boolean }>({ col: 'sales', desc: true });
  // One-shot: bypass the server's 5-minute cache for the next load only.
  const [forceRefresh, setForceRefresh] = useState(false);

  const [start, end] = preset === 'custom' ? custom : presetRange(preset);
  const path = start && end && start <= end
    ? `/api/insights/sales-report?start=${start}&end=${end}${forceRefresh ? '&refresh=true' : ''}`
    : null;
  const { data, error, loading, reload } = useInsight<SalesReportResponse>(path);
  useEffect(() => {
    // The fresh result is now cached server-side; later loads can use it.
    if (forceRefresh && !loading && (data || error)) setForceRefresh(false);
  }, [forceRefresh, loading, data, error]);

  const rows = useMemo(() => {
    if (!data) return [];
    const list = groupRows(data, group, filters);
    const dir = sort.desc ? -1 : 1;
    return [...list].sort((a, b) => {
      const x = a[sort.col]; const y = b[sort.col];
      if (typeof x === 'string' && typeof y === 'string') return x.localeCompare(y) * dir;
      return ((x as number ?? -Infinity) - (y as number ?? -Infinity)) * dir;
    });
  }, [data, group, filters, sort]);
  const hl = useMemo(() => (data ? highlights(data, filters) : null), [data, filters]);

  const options = useMemo(() => {
    if (!data) return { customers: [], brands: [], reps: [], products: [] };
    const brands = [...new Set(data.products.map((p) => p.brand))].sort();
    return {
      customers: [...data.customers].sort((a, b) => a.name.localeCompare(b.name)),
      brands,
      reps: [...data.reps].sort(),
      products: [...data.products].sort((a, b) => a.name.localeCompare(b.name)),
    };
  }, [data]);

  const totals = rows.reduce((t, r) => ({ s: t.s + r.sales, p: t.p + r.priorSales, q: t.q + r.qty }), { s: 0, p: 0, q: 0 });
  const groupLabel = GROUPS.find((g) => g.id === group)?.label ?? 'Group';
  const activeFilters = Object.entries(filters).filter(([k, v]) => k !== 'search' && v).length;

  const exportCsv = () => {
    const blob = new Blob([toCsv(rows, groupLabel)], { type: 'text/csv;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url; a.download = `sales-by-${group}-${start}-to-${end}.csv`; a.click();
    URL.revokeObjectURL(url);
  };

  const header = (col: keyof Row, label: string, right = true) => (
    <th scope="col" className={`px-2 py-1.5 font-semibold ${right ? 'text-right' : 'text-left'}`}>
      <button type="button" className="hover:underline"
        onClick={() => setSort((s) => ({ col, desc: s.col === col ? !s.desc : col !== 'label' }))}>
        {label}{sort.col === col ? (sort.desc ? ' ↓' : ' ↑') : ''}
      </button>
    </th>
  );

  const select = (key: keyof Filters, label: string, items: { value: string; label: string }[]) => (
    <label className="text-xs text-slate-600 flex flex-col gap-0.5">
      {label}
      <select aria-label={label} value={filters[key]} onChange={(e) => setFilters((f) => ({ ...f, [key]: e.target.value }))}
        className="rounded border border-slate-300 px-2 py-1 text-sm text-slate-800 bg-white max-w-[12rem]">
        <option value="">All</option>
        {items.map((i) => <option key={i.value} value={i.value}>{i.label}</option>)}
      </select>
    </label>
  );

  return (
    <InsightShell title={meta.title} description={meta.description}>
      <div className="flex flex-wrap items-end gap-2">
        {(Object.keys(PRESET_LABELS) as Preset[]).map((p) => (
          <button key={p} type="button" onClick={() => setPreset(p)} aria-pressed={preset === p}
            className={`rounded-full border px-3 py-1 text-xs font-semibold ${preset === p ? 'border-slate-800 bg-slate-800 text-white' : 'border-slate-300 bg-white text-slate-700'}`}>
            {PRESET_LABELS[p]}
          </button>
        ))}
        {preset === 'custom' && (
          <span className="flex items-center gap-1 text-xs">
            <input type="date" aria-label="Start date" value={custom[0]} onChange={(e) => setCustom([e.target.value, custom[1]])}
              className="rounded border border-slate-300 px-1 py-0.5" />
            to
            <input type="date" aria-label="End date" value={custom[1]} onChange={(e) => setCustom([custom[0], e.target.value])}
              className="rounded border border-slate-300 px-1 py-0.5" />
          </span>
        )}
        <button type="button" onClick={() => setForceRefresh(true)} disabled={forceRefresh}
          className="ml-auto inline-flex items-center gap-1 text-xs text-slate-600 hover:underline">
          <RefreshCw size={12} /> Refresh from QuickBooks
        </button>
      </div>

      {data && (
        <p className="text-xs text-slate-500">
          {data.period.start} to {data.period.end} vs {data.prior_period.start} to {data.prior_period.end}
          {' · '}{data.quality.invoices_used} invoices
        </p>
      )}

      <AdvisoryNotice source={data?.source} />
      {loading && <LoadingState label="Reading two years of sales from QuickBooks…" />}
      {error && <ErrorState message={error} onRetry={reload} />}

      {data && hl && (
        <>
          <RepFieldNotice status={data.rep_field} />

          <section aria-label="Highlights" className="space-y-2">
            <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-400">
              Highlights{activeFilters ? ` (${activeFilters} filter${activeFilters > 1 ? 's' : ''} applied)` : ''}
            </h2>
            <div className="grid gap-2 grid-cols-2 lg:grid-cols-4">
              <Kpi label="Sales" now={hl.sales} before={hl.priorSales} format={money} />
              <Kpi label="Orders" now={hl.orders} before={hl.priorOrders} format={(n) => n.toLocaleString()} />
              <Kpi label="Buying customers" now={hl.customers} before={hl.priorCustomers} format={(n) => n.toLocaleString()} />
              <Kpi label="Average order" now={hl.avgOrder} before={hl.priorAvgOrder} format={money} />
            </div>
            <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
              <MiniList title="Customers growing most" rows={hl.topGrowers} empty="No growth vs last year" />
              <MiniList title="Customers down most" rows={hl.topDecliners} empty="No declines vs last year" />
              <MiniList title="Brands growing most" rows={hl.brandGrowers} empty="No growth vs last year" />
              <MiniList title="Brands down most" rows={hl.brandDecliners} empty="No declines vs last year" />
            </div>
            <p className="text-xs text-slate-600">
              <b>{hl.newCustomers.length}</b> new customers (bought now, not last year) ·{' '}
              <b>{hl.lostCustomers.length}</b> customers not buying this period who did last year
              {hl.lostCustomers.length > 0 && <>: {hl.lostCustomers.slice(0, 5).join(', ')}{hl.lostCustomers.length > 5 ? '…' : ''}</>}
            </p>
          </section>

          <section aria-label="Breakdown" className="space-y-2">
            <div className="flex flex-wrap items-end gap-3">
              <div className="flex flex-col gap-0.5 text-xs text-slate-600">
                Group by
                <div className="flex rounded border border-slate-300 overflow-hidden">
                  {GROUPS.map((g) => (
                    <button key={g.id} type="button" aria-pressed={group === g.id} onClick={() => setGroup(g.id)}
                      className={`px-3 py-1 text-sm ${group === g.id ? 'bg-slate-800 text-white' : 'bg-white text-slate-700'}`}>
                      {g.label}
                    </button>
                  ))}
                </div>
              </div>
              {select('customer', 'Customer', options.customers.map((c) => ({ value: c.id, label: c.name })))}
              {select('brand', 'Brand', options.brands.map((b) => ({ value: b, label: b || NO_BRAND })))}
              {select('rep', 'Rep', options.reps.map((r) => ({ value: r, label: r || NO_REP })))}
              {select('product', 'Product', options.products.map((p) => ({ value: p.id, label: p.name })))}
              <label className="text-xs text-slate-600 flex flex-col gap-0.5">
                Search
                <input aria-label="Search rows" value={filters.search}
                  onChange={(e) => setFilters((f) => ({ ...f, search: e.target.value }))}
                  className="rounded border border-slate-300 px-2 py-1 text-sm w-36" placeholder="Name…" />
              </label>
              {(activeFilters > 0 || filters.search) && (
                <button type="button" onClick={() => setFilters(EMPTY_FILTERS)} className="text-xs text-slate-600 underline">
                  Clear filters
                </button>
              )}
              <button type="button" onClick={exportCsv} disabled={rows.length === 0}
                className="ml-auto inline-flex items-center gap-1 rounded border border-slate-300 bg-white px-2 py-1 text-xs font-semibold disabled:opacity-50">
                <Download size={12} /> Export CSV
              </button>
            </div>

            <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
              <table className="w-full text-sm">
                <thead className="bg-slate-50 text-xs text-slate-600">
                  <tr>
                    {header('label', groupLabel, false)}
                    {header('sales', 'This period')}
                    {header('priorSales', 'Last year')}
                    {header('change', 'Change')}
                    {header('changePct', '%')}
                    {header('qty', 'Qty')}
                    {header('orders', 'Orders')}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {rows.length === 0 && (
                    <tr><td colSpan={7} className="px-2 py-4 text-center text-xs text-slate-400">No sales match these filters.</td></tr>
                  )}
                  {rows.map((r) => (
                    <tr key={r.key}>
                      <td className="px-2 py-1.5 text-slate-800">{r.label}</td>
                      <td className="px-2 py-1.5 text-right font-medium">{money2(r.sales)}</td>
                      <td className="px-2 py-1.5 text-right text-slate-600">{money2(r.priorSales)}</td>
                      <td className={`px-2 py-1.5 text-right ${r.change >= 0 ? 'text-emerald-700' : 'text-red-700'}`}>{money2(r.change)}</td>
                      <td className="px-2 py-1.5 text-right"><Change value={r.change} pct={r.changePct} /></td>
                      <td className="px-2 py-1.5 text-right text-slate-600">{r.qty.toLocaleString()}</td>
                      <td className="px-2 py-1.5 text-right text-slate-600">{r.orders}</td>
                    </tr>
                  ))}
                </tbody>
                {rows.length > 0 && (
                  <tfoot className="bg-slate-50 text-sm font-semibold">
                    <tr>
                      <td className="px-2 py-1.5">Total ({rows.length})</td>
                      <td className="px-2 py-1.5 text-right">{money2(totals.s)}</td>
                      <td className="px-2 py-1.5 text-right">{money2(totals.p)}</td>
                      <td className="px-2 py-1.5 text-right">{money2(totals.s - totals.p)}</td>
                      <td className="px-2 py-1.5 text-right"><Change value={totals.s - totals.p} pct={totals.p ? ((totals.s - totals.p) / Math.abs(totals.p)) * 100 : null} /></td>
                      <td className="px-2 py-1.5 text-right">{totals.q.toLocaleString()}</td>
                      <td className="px-2 py-1.5" />
                    </tr>
                  </tfoot>
                )}
              </table>
            </div>
            <p className="text-xs text-slate-500">{data.basis}</p>
          </section>

          {data.can_edit_brands && <BrandEditor data={data} onSaved={reload} />}
          {!data.brand_edits_available && (
            <p className="text-xs text-slate-500">Brand editing is not set up on this server yet; brands come from QuickBooks categories.</p>
          )}
        </>
      )}
    </InsightShell>
  );
}
