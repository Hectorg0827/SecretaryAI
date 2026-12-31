import { useState } from 'react';
import type { InsightMeta } from '../registry';
import { AdvisoryNotice, ErrorState, InsightShell, LoadingState, useInsight, type AdvisoryFields } from '../ui';
import { Badge, BasisNote, Cell, Table, inputClass, money, pct, type DataBasis } from '../brandPortfolio';

export const meta: InsightMeta = {
  slug: 'brand-lifecycle',
  title: 'Brand life stages',
  description: 'Which brands are launching, growing, steady or declining, from your sales history, with what to do next.',
  group: 'Growth',
  roles: ['owner', 'manager'],
};

type Stage = 'launch' | 'growth' | 'mature' | 'decline' | 'inactive' | 'insufficient_history';

interface BrandRow {
  brand: string;
  stage: Stage;
  explanation: string;
  recommended_actions: string[];
  monthly_cases: (number | null)[];
  change_3m_pct: number | null;
  net_sales: number | null;
  suppliers: string[];
}

interface LifecycleResponse extends AdvisoryFields {
  months: string[];
  stage_counts: Partial<Record<Stage, number>>;
  brands: BrandRow[];
  basis: DataBasis;
}

const STAGES: Record<Stage, { label: string; tone: 'green' | 'amber' | 'red' | 'slate' | 'sky' }> = {
  launch: { label: 'Launch', tone: 'sky' },
  growth: { label: 'Growing', tone: 'green' },
  mature: { label: 'Steady', tone: 'slate' },
  decline: { label: 'Declining', tone: 'red' },
  inactive: { label: 'No sales', tone: 'amber' },
  insufficient_history: { label: 'Too new to judge', tone: 'slate' },
};

export default function BrandLifecycle() {
  const [months, setMonths] = useState(12);
  const { data, error, loading, reload } = useInsight<LifecycleResponse>(`/api/insights/brand-lifecycle?months=${months}`);
  return (
    <InsightShell title={meta.title} description={meta.description}>
      <AdvisoryNotice source="connected_data" />
      <label className="text-sm text-slate-600">
        Look back{' '}
        <select aria-label="Months" value={months} onChange={(e) => setMonths(Number(e.target.value))} className={inputClass}>
          {[6, 12, 18, 24].map((m) => <option key={m} value={m}>{m} months</option>)}
        </select>
      </label>
      {loading && <LoadingState />}
      {error && <ErrorState message={error} onRetry={reload} />}
      {data && !loading && (
        <>
          <div className="flex flex-wrap gap-2">
            {(Object.keys(STAGES) as Stage[]).filter((s) => data.stage_counts[s]).map((s) => (
              <Badge key={s} tone={STAGES[s].tone}>{STAGES[s].label}: {data.stage_counts[s]}</Badge>
            ))}
          </div>
          {data.brands.length === 0 ? <p className="text-sm text-slate-500">No brands with sales or stock yet.</p> : (
            <Table head={['Brand', 'Stage', 'Why', 'What to do', 'Sales', 'Last 3 months']}>
              {data.brands.map((row) => (
                <tr key={row.brand}>
                  <Cell>
                    <div className="font-semibold text-slate-800">{row.brand}</div>
                    {row.suppliers.length > 0 && <div className="text-xs text-slate-400">{row.suppliers.join(', ')}</div>}
                  </Cell>
                  <Cell><Badge tone={STAGES[row.stage].tone}>{STAGES[row.stage].label}</Badge></Cell>
                  <Cell><span className="text-xs">{row.explanation}</span></Cell>
                  <Cell>
                    <ul className="list-disc pl-4 text-xs space-y-0.5">
                      {row.recommended_actions.map((a) => <li key={a}>{a}</li>)}
                    </ul>
                  </Cell>
                  <Cell right>{money(row.net_sales)}</Cell>
                  <Cell right>{pct(row.change_3m_pct)}</Cell>
                </tr>
              ))}
            </Table>
          )}
          <BasisNote basis={data.basis} />
        </>
      )}
    </InsightShell>
  );
}
