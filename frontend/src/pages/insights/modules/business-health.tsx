import { useState, type FormEvent } from 'react';
import { api } from '../../../lib/api';
import type { InsightMeta } from '../registry';
import { AdvisoryNotice, ErrorState, InsightShell, LoadingState, useInsight } from '../ui';

export const meta: InsightMeta = {
  slug: 'business-health',
  title: 'Business health & what-if',
  description: 'Sales, margin, stock and risks at a glance, where work is piling up, and what a cost or price change would do to margin.',
  group: 'Operations',
  roles: ['owner', 'manager'],
};

interface Block { status: string; reason?: string; source?: string; as_of?: string; [key: string]: unknown }

export interface HealthResponse {
  as_of: string;
  sales: Block; margin: Block; cash: Block; receivables: Block; stock: Block; accounts: Block;
  open_risks: { risk: string; source: string; as_of: string }[];
}

export interface BottleneckResponse {
  ranked: { key: string; rank: number; label: string; count: number; past_threshold: number;
    threshold_days: number; oldest_age_days: number | null; who_can_unblock: string }[];
  unavailable: { key: string; label: string }[];
}

export interface WhatIfResponse {
  headline: string;
  products: { sku: string; name: string; brand: string; margin_pct: string; new_margin_pct: string;
    margin_per_case: string; new_margin_per_case: string; profit_change_90d: string | null }[];
  by_brand: { brand: string; margin_pct: string | null; new_margin_pct: string | null; profit_change_90d: string }[];
  skipped: { sku: string; name: string; reason: string }[];
  assumptions: string[];
  data_sources: string[];
}

function Tile({ label, block, value }: { label: string; block: Block; value: string }) {
  const ok = block.status === 'ok';
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-3">
      <div className="text-xs uppercase tracking-wider text-slate-400">{label}</div>
      <div className="text-lg font-semibold text-slate-900">{ok ? value : 'Not available'}</div>
      <div className="text-xs text-slate-500">{ok ? `${block.source} · ${block.as_of ?? ''}` : block.reason}</div>
    </div>
  );
}

function WhatIf() {
  const [kind, setKind] = useState('freight_change');
  const [pct, setPct] = useState('10');
  const [result, setResult] = useState<WhatIfResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setBusy(true); setError(null);
    api.post<WhatIfResponse>('/api/leadership/what-if', { kind, percent_change: pct })
      .then(setResult)
      .catch((err: unknown) => { setResult(null); setError(err instanceof Error ? err.message : 'Not available'); })
      .finally(() => setBusy(false));
  };
  return (
    <section className="space-y-3">
      <h2 className="text-lg font-semibold text-slate-900">What if…</h2>
      <form onSubmit={submit} className="flex flex-wrap gap-2 items-center text-sm">
        <select aria-label="What changes" value={kind} onChange={(e) => setKind(e.target.value)} className="rounded-lg border px-2 py-1">
          <option value="freight_change">Freight cost</option>
          <option value="product_cost_change">Supplier (product) cost</option>
          <option value="price_change">Our selling price</option>
        </select>
        <span>changes by</span>
        <input aria-label="Percent change" value={pct} onChange={(e) => setPct(e.target.value)} inputMode="decimal"
          className="w-20 rounded-lg border px-2 py-1" />
        <span>%</span>
        <button type="submit" disabled={busy} className="rounded-lg bg-slate-900 text-white font-semibold px-3 py-1">Calculate</button>
      </form>
      {error && <ErrorState message={error} />}
      {result && (
        <div className="space-y-2 text-sm">
          <div className="font-semibold">{result.headline}</div>
          <table className="w-full">
            <thead><tr className="text-left text-xs text-slate-400"><th>Brand</th><th>Margin now</th><th>After</th><th>90-day profit change</th></tr></thead>
            <tbody>
              {result.by_brand.map((b) => (
                <tr key={b.brand}><td>{b.brand}</td><td>{b.margin_pct ?? '—'}%</td><td>{b.new_margin_pct ?? '—'}%</td><td>${b.profit_change_90d}</td></tr>
              ))}
            </tbody>
          </table>
          {result.skipped.length > 0 && (
            <p className="text-xs text-slate-500">{result.skipped.length} product(s) left out because data is missing (for example {result.skipped[0].name}: {result.skipped[0].reason}).</p>
          )}
          <ul className="text-xs text-slate-500 list-disc pl-5">{result.assumptions.map((a) => <li key={a}>{a}</li>)}</ul>
          <p className="text-xs text-slate-500">Data used: {result.data_sources.join(', ') || 'none'}</p>
        </div>
      )}
    </section>
  );
}

export default function BusinessHealthInsight() {
  const health = useInsight<HealthResponse>('/api/leadership/health');
  const jams = useInsight<BottleneckResponse>('/api/leadership/bottlenecks');
  const h = health.data;
  return (
    <InsightShell title={meta.title} description={meta.description}>
      <AdvisoryNotice source="connected_data" />
      {health.loading && <LoadingState />}
      {health.error && <ErrorState message={health.error} onRetry={health.reload} />}
      {h && (
        <div className="grid gap-3 md:grid-cols-3">
          <Tile label="Sales, last 30 days" block={h.sales} value={`$${String(h.sales.sales_30d ?? '')}`} />
          <Tile label="Gross margin" block={h.margin} value={`${String(h.margin.gross_margin_pct ?? '')}%`} />
          <Tile label="Cash" block={h.cash} value="" />
          <Tile label="Customers owe us" block={h.receivables} value={`$${String(h.receivables.open_receivables ?? '')}`} />
          <Tile label="Stock" block={h.stock} value={`${String(h.stock.out_of_stock ?? 0)} out · ${String(h.stock.critical ?? 0)} critical`} />
          <Tile label="Accounts at risk" block={h.accounts} value={String(h.accounts.at_risk ?? '')} />
        </div>
      )}
      {h && h.open_risks.length > 0 && (
        <ul className="text-sm text-red-700 list-disc pl-5">
          {h.open_risks.map((r) => <li key={r.risk}>{r.risk} <span className="text-xs text-slate-500">({r.source})</span></li>)}
        </ul>
      )}
      <section className="space-y-2">
        <h2 className="text-lg font-semibold text-slate-900">Where work is piling up</h2>
        {jams.error && <ErrorState message={jams.error} onRetry={jams.reload} />}
        {jams.data && jams.data.ranked.length === 0 && <p className="text-sm text-slate-500">Nothing is piling up in the areas checked.</p>}
        <ol className="space-y-1 text-sm">
          {jams.data?.ranked.map((c) => (
            <li key={c.key} className="rounded-lg border border-slate-200 bg-white px-3 py-2">
              <span className="font-semibold">{c.rank}. {c.label}</span>: {c.count} waiting, {c.past_threshold} late,
              {' '}oldest {c.oldest_age_days ?? '—'} days · <span className="text-slate-500">{c.who_can_unblock}</span>
            </li>
          ))}
        </ol>
        {jams.data && jams.data.unavailable.length > 0 && (
          <p className="text-xs text-amber-700">Could not check: {jams.data.unavailable.map((u) => u.label).join(', ')}</p>
        )}
      </section>
      <WhatIf />
    </InsightShell>
  );
}
