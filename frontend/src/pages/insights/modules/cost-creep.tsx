import type { InsightMeta } from '../registry';
import {
  AdvisoryNotice, ErrorState, InsightShell, LoadingState, useInsight, type AdvisoryFields,
} from '../ui';
import { dollars } from './pricing-integrity';

export const meta: InsightMeta = {
  slug: 'cost-creep',
  title: 'Cost creep across shipments',
  description: 'Freight, duty, broker, FOB and insurance cost per case over your recent shipments, with the yearly cost of each increase.',
  group: 'Pricing',
  roles: ['owner', 'manager', 'pricing_billbacks'],
};

export type CreepAlert = {
  severity: 'alert' | 'critical'; title: string; message: string; yearly_impact: string | null;
  includes_unverified_costs: boolean;
};

export type CreepTrend = {
  source: string; scope: string; component: string; component_label: string; status: string;
  currency?: string;
  change_pct?: string | null; yearly_impact?: string | null; annual_volume_basis: string;
  shipments: { shipment_ref: string; as_of: string; per_case: string }[];
};

export interface CostCreepResponse extends AdvisoryFields {
  window_shipments: number;
  alerts: CreepAlert[];
  trends: CreepTrend[];
}

const STATUS: Record<string, string> = {
  creeping_up: 'Creeping up', stable: 'Stable', falling: 'Falling', insufficient_history: 'Not enough shipments yet',
};

/** Per-series money: each trend stays in its own currency (no FX conversion). */
export function inCurrency(value: string | null | undefined, currency?: string): string {
  if (!currency || currency === 'USD') return dollars(value);
  return value === null || value === undefined ? '—' : `${currency} ${dollars(value).replace('$', '')}`;
}

export default function CostCreep() {
  const { data, error, loading, reload } = useInsight<CostCreepResponse>('/api/insights/cost-creep');
  return (
    <InsightShell title={meta.title} description={meta.description}>
      <AdvisoryNotice source="connected_data" />
      {loading && <LoadingState label="Comparing shipment costs…" />}
      {error && <ErrorState message={error} onRetry={reload} />}
      {data && data.trends.length === 0 && (
        <p role="status" className="rounded-lg bg-amber-50 p-4 text-sm text-amber-900">
          No shipment costs have been recorded yet, so there is nothing to compare.
        </p>
      )}
      {data && data.alerts.length > 0 && (
        <section aria-label="Cost increases" className="space-y-2">
          {data.alerts.map((alert) => (
            <div key={alert.title} role="alert"
              className={`rounded-lg border p-3 text-sm ${alert.severity === 'critical' ? 'border-red-300 bg-red-50 text-red-800' : 'border-amber-300 bg-amber-50 text-amber-900'}`}>
              <strong>{alert.title}</strong>
              <div>{alert.message}</div>
              {alert.includes_unverified_costs && <div className="text-xs">Includes costs not yet verified.</div>}
            </div>
          ))}
        </section>
      )}
      {data && data.trends.length > 0 && (
        <section aria-label="Cost trends" className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
          <table className="w-full text-left text-sm">
            <thead className="bg-slate-50 text-slate-600"><tr>
              <th className="p-2">Product</th><th className="p-2">Cost</th><th className="p-2">Per case by shipment</th>
              <th className="p-2">Change</th><th className="p-2">Yearly impact</th>
            </tr></thead>
            <tbody>
              {data.trends.map((t) => (
                <tr key={`${t.source}-${t.scope}-${t.component}`} className="border-t border-slate-100">
                  <td className="p-2">{t.scope === 'ALL' ? 'All products' : t.scope}</td>
                  <td className="p-2">{t.component_label}<div className="text-xs text-slate-500">{STATUS[t.status] ?? t.status}</div></td>
                  <td className="p-2">{t.shipments.map((s) => inCurrency(s.per_case, t.currency)).join(' → ')}</td>
                  <td className="p-2">{t.change_pct ? `${t.change_pct}%` : '—'}</td>
                  <td className="p-2">{t.yearly_impact ? inCurrency(t.yearly_impact, t.currency) : (t.annual_volume_basis === 'unknown' ? 'Volume needed' : '—')}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
    </InsightShell>
  );
}
