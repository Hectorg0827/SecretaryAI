/** Shared pieces for the brand, portfolio and purchasing insight pages. */
import type { ReactNode } from 'react';

/** Source disclosure every brand/portfolio response carries (backend _brand_data.basis). */
export interface DataBasis {
  source_system: string;
  as_of: string;
  window: { start: string; end: string };
  currency: string;
  unit_of_measure: string;
  accounting_reconciled: boolean;
  brand_source_counts: Record<string, number>;
  gaps: string[];
  rows_skipped: number;
  lines_not_in_catalog: number;
}

const GAP_TEXT: Record<string, string> = {
  customer_states_unavailable: 'Customer states could not be read, so territories show as unknown.',
  brand_hints_unavailable: 'QuickBooks product groups could not be read; each product counts as its own brand.',
  brand_overrides_unavailable: 'Your own brand settings could not be read.',
  customer_channels_unavailable: 'Customer channels could not be read.',
  purchase_orders_unavailable: 'QuickBooks purchase orders could not be read, so suppliers are unknown.',
};

export const money = (value: number | null | undefined) =>
  value == null ? '—' : value.toLocaleString(undefined, { style: 'currency', currency: 'USD' });
export const pct = (value: number | null | undefined) => (value == null ? '—' : `${value.toFixed(1)}%`);
export const qty = (value: number | null | undefined) => (value == null ? '—' : value.toLocaleString());

export function BasisNote({ basis }: { basis: DataBasis | null | undefined }) {
  if (!basis) return null;
  const counts = basis.brand_source_counts ?? {};
  return (
    <div className="space-y-1 text-xs text-slate-500">
      <p>
        Source: QuickBooks, read {new Date(basis.as_of).toLocaleString()} ({basis.window.start} to {basis.window.end}).
        Quantities as invoiced; amounts in your QuickBooks currency; not reconciled with your accounting close.
        {counts.product ? ` ${counts.product} product(s) have no brand in QuickBooks and count as their own brand.` : ''}
      </p>
      {basis.gaps.map((gap) => (
        <p key={gap} className="text-amber-700">{GAP_TEXT[gap] ?? gap.replace(/_/g, ' ')}</p>
      ))}
      {basis.rows_skipped > 0 && (
        <p className="text-amber-700">{basis.rows_skipped} record(s) could not be read and were left out.</p>
      )}
    </div>
  );
}

export function Table({ head, children }: { head: string[]; children: ReactNode }) {
  return (
    <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
      <table className="w-full text-sm">
        <thead className="bg-slate-50 text-xs text-slate-500">
          <tr>{head.map((h) => <th key={h} className="px-4 py-2 text-left font-medium">{h}</th>)}</tr>
        </thead>
        <tbody className="divide-y divide-slate-100">{children}</tbody>
      </table>
    </div>
  );
}

export function Cell({ children, right = false }: { children: ReactNode; right?: boolean }) {
  return <td className={`px-4 py-2.5 text-slate-700 ${right ? 'text-right' : ''}`}>{children}</td>;
}

export function Badge({ tone, children }: { tone: 'green' | 'amber' | 'red' | 'slate' | 'sky'; children: ReactNode }) {
  const tones = {
    green: 'bg-emerald-100 text-emerald-700', amber: 'bg-amber-100 text-amber-700',
    red: 'bg-red-100 text-red-700', slate: 'bg-slate-100 text-slate-600', sky: 'bg-sky-100 text-sky-700',
  };
  return <span className={`text-xs font-semibold px-2 py-1 rounded-lg ${tones[tone]}`}>{children}</span>;
}

/** Save text the server produced as a file in the browser. */
export function downloadText(filename: string, text: string, type: string) {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

export const inputClass = 'rounded-lg border border-slate-200 bg-white px-2 py-1 text-sm';
export const buttonClass = 'rounded-lg bg-slate-900 px-3 py-1.5 text-sm font-semibold text-white disabled:opacity-50';
