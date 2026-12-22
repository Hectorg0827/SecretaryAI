import { useState } from 'react';
import { api } from '../../../lib/api';
import type { InsightMeta } from '../registry';
import {
  AdvisoryNotice, ErrorState, InsightShell, LoadingState, useInsight, type AdvisoryFields,
} from '../ui';
import { dollars } from './pricing-integrity';

export const meta: InsightMeta = {
  slug: 'landed-price-builder',
  title: 'Landed cost & state price builder',
  description: 'Landed cost per case and per bottle from your recorded costs, then FOB → landed → wholesale → retail shelf price for a state using the rates you enter.',
  group: 'Pricing',
  roles: ['owner', 'manager', 'pricing_billbacks'],
};

export type LandedItem = {
  sku: string; cost_as_of: string; fob_per_case: string | null; landed_per_case: string | null;
  landed_per_bottle: string | null; bottles_per_case: number | null; status: 'final' | 'estimated';
  missing_components: string[];
};

export interface LandedResponse extends AdvisoryFields { items: LandedItem[] }

export type LadderStep = {
  step: string; status: 'calculated' | 'rate_needed' | 'not_available'; missing_inputs: string[];
  per_case: string | null; per_bottle: string | null; formula: string;
};

export interface LadderResponse extends AdvisoryFields {
  sku: string; state_code: string; steps: LadderStep[]; inputs_missing: string[]; complete: boolean;
}

const STEP: Record<string, string> = {
  fob: 'FOB', landed: 'Landed', importer_price: 'Your selling price', wholesale_price: 'Wholesale',
  retail_shelf_price: 'Retail shelf', retail_shelf_price_with_tax: 'Shelf incl. sales tax',
};

export default function LandedPriceBuilder() {
  const { data, error, loading, reload } = useInsight<LandedResponse>('/api/insights/landed-price-builder');
  const [sku, setSku] = useState('');
  const [state, setState] = useState('');
  const [ladder, setLadder] = useState<LadderResponse | null>(null);
  const [ladderError, setLadderError] = useState<string | null>(null);

  const build = async (event: React.FormEvent) => {
    event.preventDefault();
    setLadderError(null);
    try {
      setLadder(await api.get<LadderResponse>(
        `/api/insights/landed-price-builder/ladder?sku=${encodeURIComponent(sku)}&state=${encodeURIComponent(state)}`,
      ));
    } catch (err) {
      setLadder(null);
      setLadderError(err instanceof Error ? err.message : 'Price ladder unavailable.');
    }
  };

  return (
    <InsightShell title={meta.title} description={meta.description}>
      <AdvisoryNotice source="connected_data" />
      {loading && <LoadingState label="Reading recorded costs…" />}
      {error && <ErrorState message={error} onRetry={reload} />}
      {data && data.items.length === 0 && (
        <p role="status" className="rounded-lg bg-amber-50 p-4 text-sm text-amber-900">
          No shipment costs have been recorded yet, so landed cost cannot be calculated.
        </p>
      )}
      {data && data.items.length > 0 && (
        <section aria-label="Landed cost" className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
          <table className="w-full text-left text-sm">
            <thead className="bg-slate-50 text-slate-600"><tr>
              <th className="p-2">SKU</th><th className="p-2">FOB / case</th><th className="p-2">Landed / case</th>
              <th className="p-2">Landed / bottle</th><th className="p-2">Status</th>
            </tr></thead>
            <tbody>
              {data.items.map((item) => (
                <tr key={item.sku} className="border-t border-slate-100">
                  <td className="p-2">{item.sku}<div className="text-xs text-slate-500">as of {item.cost_as_of}</div></td>
                  <td className="p-2">{dollars(item.fob_per_case)}</td>
                  <td className="p-2 font-semibold">{dollars(item.landed_per_case)}</td>
                  <td className="p-2">{item.landed_per_bottle ? dollars(item.landed_per_bottle) : 'Bottles per case needed'}</td>
                  <td className="p-2">{item.status === 'final' ? 'Final' : `Estimated${item.missing_components.length ? ` (missing ${item.missing_components.join(', ').replace(/_/g, ' ')})` : ''}`}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
      <form aria-label="State price builder" onSubmit={build} className="flex flex-wrap items-end gap-2 text-sm">
        <label className="flex flex-col">SKU<input name="sku" value={sku} onChange={(e) => setSku(e.target.value)} required /></label>
        <label className="flex flex-col">State<input name="state" value={state} maxLength={2} onChange={(e) => setState(e.target.value)} required /></label>
        <button type="submit" className="rounded bg-slate-800 px-3 py-1 text-white">Build price ladder</button>
      </form>
      {ladderError && <ErrorState message={ladderError} />}
      {ladder && (
        <section aria-label="Price ladder" className="rounded-xl border border-slate-200 bg-white p-3 text-sm">
          <h2 className="font-semibold">{ladder.sku} in {ladder.state_code}</h2>
          <ol className="mt-2 space-y-1">
            {ladder.steps.map((step) => (
              <li key={step.step}>
                <strong>{STEP[step.step] ?? step.step}:</strong>{' '}
                {step.status === 'calculated'
                  ? `${dollars(step.per_case)} per case${step.per_bottle ? `, ${dollars(step.per_bottle)} per bottle` : ''}`
                  : step.status === 'rate_needed'
                    ? `Rate needed (${step.missing_inputs.join(', ').replace(/_/g, ' ')})`
                    : 'Waiting for an earlier step'}
              </li>
            ))}
          </ol>
          <p className="mt-2 text-xs text-slate-500">
            State markups and taxes come only from what your company entered. Lion BI does not supply legal tax rates. Draft prices only.
          </p>
        </section>
      )}
    </InsightShell>
  );
}
