import { useState } from 'react';
import type { InsightMeta } from '../registry';
import { AdvisoryNotice, ErrorState, InsightShell, LoadingState, useInsight, type AdvisoryFields } from '../ui';
import { Badge, BasisNote, Cell, Table, inputClass, pct, qty, type DataBasis } from '../brandPortfolio';

export const meta: InsightMeta = {
  slug: 'brand-cannibalization',
  title: 'Brands stealing sales from each other',
  description: 'Where one of your brands grew in an account while another of yours fell there, compared with that brand elsewhere.',
  group: 'Growth',
  roles: ['owner', 'manager'],
};

interface Pair {
  gaining_brand: string;
  losing_brand: string;
  shared_accounts: number;
  substituted_cases: number | null;
  losing_change_in_shared_accounts_pct: number | null;
  losing_change_in_other_accounts_pct: number | null;
  likely_cannibalization: boolean;
  explanation: string;
}

interface Response extends AdvisoryFields {
  period: { start: string; end: string };
  previous_period: { start: string; end: string };
  pairs: Pair[];
  likely_pairs: number;
  basis: DataBasis;
}

export default function BrandCannibalization() {
  const [weeks, setWeeks] = useState(13);
  const { data, error, loading, reload } = useInsight<Response>(`/api/insights/brand-cannibalization?weeks=${weeks}`);
  return (
    <InsightShell title={meta.title} description={meta.description}>
      <AdvisoryNotice source="connected_data" />
      <label className="text-sm text-slate-600">
        Compare the last{' '}
        <select aria-label="Weeks" value={weeks} onChange={(e) => setWeeks(Number(e.target.value))} className={inputClass}>
          {[8, 13, 26].map((w) => <option key={w} value={w}>{w} weeks</option>)}
        </select>
      </label>
      {loading && <LoadingState />}
      {error && <ErrorState message={error} onRetry={reload} />}
      {data && !loading && (
        <>
          <p className="text-sm text-slate-700">
            {data.likely_pairs === 0 ? 'No clear cannibalization found.' : `${data.likely_pairs} likely case(s) found.`}
          </p>
          {data.pairs.length > 0 && (
            <Table head={['Growing brand', 'Losing brand', 'Accounts', 'Cases switched', 'Loser in those accounts', 'Loser elsewhere', 'Verdict']}>
              {data.pairs.map((p) => (
                <tr key={`${p.gaining_brand}>${p.losing_brand}`} title={p.explanation}>
                  <Cell>{p.gaining_brand}</Cell>
                  <Cell>{p.losing_brand}</Cell>
                  <Cell right>{p.shared_accounts}</Cell>
                  <Cell right>{qty(p.substituted_cases)}</Cell>
                  <Cell right>{pct(p.losing_change_in_shared_accounts_pct)}</Cell>
                  <Cell right>{pct(p.losing_change_in_other_accounts_pct)}</Cell>
                  <Cell>{p.likely_cannibalization ? <Badge tone="red">Likely</Badge> : <Badge tone="slate">Not clear</Badge>}</Cell>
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
