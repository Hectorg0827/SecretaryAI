import type { InsightMeta } from '../registry';
import { AdvisoryNotice, ErrorState, InsightShell, LoadingState, useInsight, type AdvisoryFields } from '../ui';
import { Badge, BasisNote, Cell, Table, money, pct, qty, type DataBasis } from '../brandPortfolio';

export const meta: InsightMeta = {
  slug: 'portfolio-health',
  title: 'Product range health',
  description: 'Selling vs dead products, gaps in your range, and how much you depend on one supplier.',
  group: 'Growth',
  roles: ['owner', 'manager'],
};

type SkuStatus = 'active' | 'slow' | 'dead' | 'dormant_no_stock' | 'not_determined';

interface Concentration {
  total: number | null;
  top_share_pct: number | null;
  hhi: number | null;
  level: 'high' | 'moderate' | 'low' | 'not_determined';
  shares: { name: string; amount: number | null; share_pct: number | null }[];
}

interface HealthResponse extends AdvisoryFields {
  counts: Record<SkuStatus, number>;
  dead_stock_value_at_cost: number | null;
  skus: { item_id: string; name: string; group: string; status: SkuStatus; days_since_last_sale: number | null;
    stock: number | null; stock_value_at_cost: number | null }[];
  range_gaps: { groups: { group: string; active_skus: number; missing_price_bands: string[]; gaps: string[] }[] };
  supplier_concentration_by_sales: Concentration;
  supplier_concentration_by_purchases: Concentration;
  basis: DataBasis;
}

const STATUS: Record<SkuStatus, { label: string; tone: 'green' | 'amber' | 'red' | 'slate' }> = {
  active: { label: 'Selling', tone: 'green' },
  slow: { label: 'Slow', tone: 'amber' },
  dead: { label: 'Dead stock', tone: 'red' },
  dormant_no_stock: { label: 'Not selling, no stock', tone: 'slate' },
  not_determined: { label: 'Not enough history', tone: 'slate' },
};

const LEVEL = { high: 'High dependence', moderate: 'Some dependence', low: 'Well spread', not_determined: 'Not known' };

function Dependence({ title, data }: { title: string; data: Concentration }) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-4 space-y-1">
      <div className="text-xs text-slate-500">{title}</div>
      <div className="text-lg font-bold text-slate-900">{LEVEL[data.level]}</div>
      {data.shares[0] && (
        <div className="text-xs text-slate-500">Largest: {data.shares[0].name} at {pct(data.top_share_pct)}</div>
      )}
    </div>
  );
}

export default function PortfolioHealth() {
  const { data, error, loading, reload } = useInsight<HealthResponse>('/api/insights/portfolio-health');
  return (
    <InsightShell title={meta.title} description={meta.description}>
      <AdvisoryNotice source="connected_data" />
      {loading && <LoadingState />}
      {error && <ErrorState message={error} onRetry={reload} />}
      {data && !loading && (
        <>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-xl border border-slate-200 bg-white p-4">
              <div className="text-xs text-slate-500">Selling (last 90 days)</div>
              <div className="text-2xl font-bold">{data.counts.active}</div>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-4">
              <div className="text-xs text-slate-500">Dead stock (no sale in 180 days)</div>
              <div className="text-2xl font-bold">{data.counts.dead}</div>
              <div className="text-xs text-slate-500">{money(data.dead_stock_value_at_cost)} at cost</div>
            </div>
            <Dependence title="Supplier dependence (sales)" data={data.supplier_concentration_by_sales} />
            <Dependence title="Supplier dependence (purchases)" data={data.supplier_concentration_by_purchases} />
          </div>
          {data.range_gaps.groups.some((g) => g.gaps.length) && (
            <section className="space-y-1">
              <h2 className="text-sm font-semibold text-slate-800">Gaps in your range</h2>
              <ul className="text-sm text-slate-700 list-disc pl-5">
                {data.range_gaps.groups.filter((g) => g.gaps.length).map((g) => (
                  <li key={g.group}>
                    {g.group}: {g.active_skus === 1 ? 'only one selling product' : `${g.active_skus} selling products`}
                    {g.missing_price_bands.length > 0 && `; nothing at ${g.missing_price_bands.join(', ')} price`}
                  </li>
                ))}
              </ul>
            </section>
          )}
          <Table head={['Product', 'Brand / group', 'Status', 'Days since last sale', 'Stock', 'Stock value at cost']}>
            {data.skus.filter((s) => s.status !== 'active').map((s) => (
              <tr key={s.item_id}>
                <Cell>{s.name || s.item_id}</Cell>
                <Cell>{s.group}</Cell>
                <Cell><Badge tone={STATUS[s.status].tone}>{STATUS[s.status].label}</Badge></Cell>
                <Cell right>{s.days_since_last_sale ?? 'none in window'}</Cell>
                <Cell right>{qty(s.stock)}</Cell>
                <Cell right>{money(s.stock_value_at_cost)}</Cell>
              </tr>
            ))}
          </Table>
          <BasisNote basis={data.basis} />
        </>
      )}
    </InsightShell>
  );
}
