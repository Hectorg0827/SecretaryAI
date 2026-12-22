import React, { useEffect, useState } from 'react';
import { api } from '../../lib/api';
import { BUTTON_SECONDARY, ErrorNote } from './logisticsShared';

export interface ContainerPlan {
  container: string;
  count: number;
  pallets: number;
  capacity_pallets: number;
  fill_pct: string | null;
  top_up_cases: string;
  note: string;
}

export interface SkuPlan {
  sku: string;
  name: string;
  status: 'order_now' | 'order_soon' | 'ok' | 'overstock' | 'unassessed';
  on_hand: string;
  on_water: string;
  on_order: string;
  safety_stock: string | null;
  safety_stock_basis: string;
  reorder_point: string | null;
  days_cover_on_hand: string | null;
  days_cover_with_inbound: string | null;
  suggested_order_cases: string;
  container_plan: ContainerPlan | null;
  flags: string[];
  notes: string[];
}

const STATUS_LABEL: Record<SkuPlan['status'], string> = {
  order_now: 'Order now',
  order_soon: 'Order soon',
  ok: 'OK',
  overstock: 'Too much stock',
  unassessed: 'Not enough sales data',
};

const FLAG_LABEL: Record<string, string> = {
  slow_mover: 'Slow mover',
  dead_stock: 'No sales',
  no_sale_90_days: 'No sale in 90 days',
};

/** Plain-language label for a backend flag such as "aging_stock:L2026A". */
export function flagLabel(flag: string): string {
  const [kind, lot] = flag.split(':');
  if (kind === 'aging_stock') return `Old stock (lot ${lot})`;
  if (kind === 'expiring_soon') return `Expires soon (lot ${lot})`;
  return FLAG_LABEL[kind] ?? kind;
}

/** Numbers come from the server as exact decimal strings; show them without rounding errors. */
function qty(value: string | null): string {
  if (value == null) return '—';
  const [whole, frac] = value.split('.');
  const trimmed = frac ? frac.replace(/0+$/, '') : '';
  return (trimmed ? `${whole}.${trimmed}` : whole).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
}

/**
 * Reorder points, safety stock, stock on the water and container fill per SKU,
 * from GET /api/logistics/inventory/plan. Suggestions only; a failed read is
 * shown as an error, never as an empty plan.
 */
export function StockPlanning() {
  const [rows, setRows] = useState<SkuPlan[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    let current = true;
    setLoading(true);
    setError(null);
    api.get<{ skus: SkuPlan[] }>('/api/logistics/inventory/plan').then((data) => {
      if (!Array.isArray(data?.skus)) throw new Error('The stock plan is unavailable.');
      if (current) setRows(data.skus);
    }).catch((reason: unknown) => {
      if (!current) return;
      setRows([]);
      setError(reason ?? new Error('The stock plan is unavailable.'));
    }).finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [revision]);

  return (
    <section className="p-4 sm:p-6 space-y-4" aria-label="Stock planning">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="font-semibold text-slate-900">Stock planning</h2>
          <p className="text-sm text-slate-600 max-w-2xl">
            Reorder point and safety stock per product, counting stock already on the water.
            Order sizes respect minimum orders, full pallets and container space. These are suggestions only.
          </p>
        </div>
        <button type="button" disabled={loading} onClick={() => setRevision((v) => v + 1)}
          className={BUTTON_SECONDARY}>Refresh</button>
      </div>
      {loading ? (
        <div role="status" aria-label="Loading stock plan" className="h-24 bg-slate-100 rounded-lg animate-pulse" />
      ) : error ? (
        <ErrorNote error={error} fallback="The stock plan is unavailable." />
      ) : rows.length === 0 ? (
        <p className="text-sm text-slate-600">No products to plan yet.</p>
      ) : (
        <div className="overflow-x-auto border border-slate-200 rounded-xl">
          <table className="w-full text-sm">
            <thead className="bg-white border-b border-slate-100">
              <tr>
                {['Product', 'Status', 'On hand', 'On the water', 'Safety stock', 'Reorder point',
                  'Days of stock (incl. inbound)', 'Suggested order', 'Notes'].map((h) => (
                  <th key={h} className="px-4 py-3 text-left text-xs font-semibold text-slate-600 uppercase whitespace-nowrap">{h}</th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {rows.map((r) => (
                <tr key={r.sku}>
                  <td className="px-4 py-3">
                    <div className="font-semibold text-slate-800">{r.name || r.sku}</div>
                    <div className="text-xs text-slate-600 font-mono">{r.sku}</div>
                  </td>
                  <td className="px-4 py-3 whitespace-nowrap">{STATUS_LABEL[r.status] ?? r.status}</td>
                  <td className="px-4 py-3">{qty(r.on_hand)}</td>
                  <td className="px-4 py-3">{qty(r.on_water)}</td>
                  <td className="px-4 py-3">
                    {qty(r.safety_stock)}
                    {r.safety_stock_basis.startsWith('estimated') && <span className="text-xs text-slate-500"> (estimate)</span>}
                  </td>
                  <td className="px-4 py-3">{qty(r.reorder_point)}</td>
                  <td className="px-4 py-3">
                    {qty(r.days_cover_on_hand)} → {qty(r.days_cover_with_inbound)}
                  </td>
                  <td className="px-4 py-3">
                    {r.suggested_order_cases !== '0' ? `${qty(r.suggested_order_cases)} cases` : '—'}
                    {r.container_plan && <div className="text-xs text-slate-600 max-w-xs">{r.container_plan.note}</div>}
                  </td>
                  <td className="px-4 py-3 text-xs text-slate-600">
                    {r.flags.map((f) => <div key={f}>{flagLabel(f)}</div>)}
                    {r.notes.map((n) => <div key={n}>{n}</div>)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
