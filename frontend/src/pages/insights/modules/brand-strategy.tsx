import { useState } from 'react';
import type { InsightMeta } from '../registry';
import { AdvisoryNotice, ErrorState, InsightShell, LoadingState, useInsight, type AdvisoryFields } from '../ui';
import { Badge, BasisNote, Cell, Table, inputClass, money, pct, type DataBasis } from '../brandPortfolio';

export const meta: InsightMeta = {
  slug: 'brand-strategy',
  title: 'Where to grow or cut back',
  description: 'Brands, states and sales channels ranked: grow, keep, fix or review for dropping, each with the reason.',
  group: 'Growth',
  roles: ['owner', 'manager'],
};

type Action = 'grow' | 'keep' | 'fix' | 'review_drop';

interface Row {
  name: string;
  action: Action;
  why: string;
  net_sales: number | null;
  growth_pct: number | null;
  margin_pct: number | null;
  share_pct: number | null;
  coverage_pct: number | null;
}

interface StrategyResponse extends AdvisoryFields {
  period: { start: string; end: string };
  brands: Row[];
  states: Row[];
  channels: Row[];
  channels_set_up: boolean;
  basis: DataBasis;
}

const ACTIONS: Record<Action, { label: string; tone: 'green' | 'slate' | 'amber' | 'red' }> = {
  grow: { label: 'Grow', tone: 'green' },
  keep: { label: 'Keep', tone: 'slate' },
  fix: { label: 'Fix', tone: 'amber' },
  review_drop: { label: 'Review: drop?', tone: 'red' },
};

function Ranked({ title, rows }: { title: string; rows: Row[] }) {
  return (
    <section className="space-y-2">
      <h2 className="text-sm font-semibold text-slate-800">{title}</h2>
      {rows.length === 0 ? <p className="text-sm text-slate-500">No sales in this period.</p> : (
        <Table head={['#', 'Name', 'Suggestion', 'Why', 'Sales', 'Change', 'Margin']}>
          {rows.map((row, i) => (
            <tr key={row.name || `unknown-${i}`}>
              <Cell>{i + 1}</Cell>
              <Cell><span className="font-semibold">{row.name || 'Unknown'}</span></Cell>
              <Cell><Badge tone={ACTIONS[row.action].tone}>{ACTIONS[row.action].label}</Badge></Cell>
              <Cell><span className="text-xs">{row.why}</span></Cell>
              <Cell right>{money(row.net_sales)}</Cell>
              <Cell right>{pct(row.growth_pct)}</Cell>
              <Cell right>{pct(row.margin_pct)}</Cell>
            </tr>
          ))}
        </Table>
      )}
    </section>
  );
}

export default function BrandStrategy() {
  const [weeks, setWeeks] = useState(13);
  const { data, error, loading, reload } = useInsight<StrategyResponse>(`/api/insights/brand-strategy?weeks=${weeks}`);
  return (
    <InsightShell title={meta.title} description={meta.description}>
      <AdvisoryNotice source="connected_data" />
      <label className="text-sm text-slate-600">
        Compare the last{' '}
        <select aria-label="Weeks" value={weeks} onChange={(e) => setWeeks(Number(e.target.value))} className={inputClass}>
          {[8, 13, 26, 52].map((w) => <option key={w} value={w}>{w} weeks</option>)}
        </select>{' '}with the same length before
      </label>
      {loading && <LoadingState />}
      {error && <ErrorState message={error} onRetry={reload} />}
      {data && !loading && (
        <>
          <Ranked title="Brands" rows={data.brands} />
          <Ranked title="States" rows={data.states} />
          {data.channels_set_up ? <Ranked title="Channels" rows={data.channels} /> : (
            <p className="text-sm text-slate-500">
              Sales channels (on-premise, off-premise, chains) are not in QuickBooks. Ask Lola or your administrator to
              tag customers with a channel to see this list.
            </p>
          )}
          <BasisNote basis={data.basis} />
        </>
      )}
    </InsightShell>
  );
}
