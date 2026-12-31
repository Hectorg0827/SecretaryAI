import type { InsightMeta } from '../registry';
import {
  AdvisoryNotice, ErrorState, InsightShell, LoadingState, useInsight, type AdvisoryFields,
} from '../ui';
import { BucketTable, dollars, type Bucket } from './pricing-integrity';

export const meta: InsightMeta = {
  slug: 'pricing-health',
  title: 'Monthly pricing health',
  description: 'Margin given away last month, by whom, how it is trending, and the fixes worth the most money.',
  group: 'Pricing',
  roles: ['owner', 'manager', 'pricing_billbacks'],
};

export interface PricingHealthResponse extends AdvisoryFields {
  report_month: string;
  giveaway_needing_action: string;
  direction: 'worse' | 'better' | 'unchanged' | 'no_history';
  change_vs_previous_month_pct: string | null;
  trend: { month: string; giveaway_needing_action: string }[];
  by_rep: Bucket[];
  by_account: Bucket[];
  by_brand: Bucket[];
  top_fixes: { action: string; giveaway: string; lines: number; sales_reps: string[] }[];
  settings_missing: string[];
  coverage_complete: boolean;
}

const DIRECTION: Record<PricingHealthResponse['direction'], string> = {
  worse: 'Worse than the month before',
  better: 'Better than the month before',
  unchanged: 'Same as the month before',
  no_history: 'No earlier month to compare',
};

export default function PricingHealth() {
  const { data, error, loading, reload } = useInsight<PricingHealthResponse>('/api/insights/pricing-health');
  const peak = data ? Math.max(1, ...data.trend.map((t) => Number(t.giveaway_needing_action))) : 1;
  return (
    <InsightShell title={meta.title} description={meta.description}>
      <AdvisoryNotice source="connected_data" />
      {loading && <LoadingState label="Building the pricing report…" />}
      {error && <ErrorState message={error} onRetry={reload} />}
      {data && data.settings_missing.length > 0 && (
        <p role="status" className="rounded-lg bg-amber-50 p-4 text-sm text-amber-900">
          Pricing settings are needed first. Open the Pricing integrity check to confirm them.
        </p>
      )}
      {data && data.settings_missing.length === 0 && (
        <>
          <div className="rounded-xl border border-slate-200 bg-white p-4">
            <div className="text-xs text-slate-500">{data.report_month}: margin given away that needs action</div>
            <div className="text-2xl font-bold text-slate-900">{dollars(data.giveaway_needing_action)}</div>
            <div className="text-sm text-slate-600">
              {DIRECTION[data.direction]}
              {data.change_vs_previous_month_pct !== null && ` (${data.change_vs_previous_month_pct}%)`}
            </div>
          </div>
          <section aria-label="Trend" className="rounded-xl border border-slate-200 bg-white p-3">
            <h2 className="text-sm font-semibold text-slate-800">Last {data.trend.length} months</h2>
            <ul className="mt-2 space-y-1 text-sm">
              {data.trend.map((point) => (
                <li key={point.month} className="flex items-center gap-2">
                  <span className="w-16 text-slate-500">{point.month}</span>
                  <span className="h-2 rounded bg-red-400" style={{ width: `${(Number(point.giveaway_needing_action) / peak) * 60}%` }} />
                  <span>{dollars(point.giveaway_needing_action)}</span>
                </li>
              ))}
            </ul>
          </section>
          <section aria-label="Top fixes" className="rounded-xl border border-slate-200 bg-white p-3">
            <h2 className="text-sm font-semibold text-slate-800">Top fixes</h2>
            {data.top_fixes.length === 0 ? <p className="text-sm text-slate-500">No fixes needed this month.</p> : (
              <ol className="list-decimal space-y-1 pl-5 text-sm">
                {data.top_fixes.map((fix) => (
                  <li key={fix.action}>{fix.action} — {dollars(fix.giveaway)} ({fix.lines} line(s); rep: {fix.sales_reps.join(', ')})</li>
                ))}
              </ol>
            )}
            <p className="mt-2 text-xs text-slate-500">Each fix needs a person to approve it. Nothing is changed automatically.</p>
          </section>
          <div className="grid gap-3 md:grid-cols-3">
            <BucketTable label="By sales rep" rows={data.by_rep} />
            <BucketTable label="By account" rows={data.by_account} />
            <BucketTable label="By brand" rows={data.by_brand} />
          </div>
          {!data.coverage_complete && (
            <p role="note" className="text-xs text-amber-800">Some invoice lines could not be checked; totals are a minimum.</p>
          )}
        </>
      )}
    </InsightShell>
  );
}
