import { useState } from 'react';
import type { InsightMeta } from '../registry';
import { AdvisoryNotice, ErrorState, InsightShell, LoadingState, useInsight, type AdvisoryFields } from '../ui';
import { BasisNote, Cell, Table, buttonClass, downloadText, inputClass, pct, qty, type DataBasis } from '../brandPortfolio';

export const meta: InsightMeta = {
  slug: 'supplier-brand-review',
  title: 'Quarterly supplier review',
  description: 'What you did with each supplier’s brands this quarter: cases sold, accounts gained and lost, coverage by state. Download it to share.',
  group: 'Supply chain',
  roles: ['owner', 'manager'],
};

interface Territory { state: string; cases: number | null; buying_accounts: number; active_accounts: number; coverage_pct: number | null }

interface BrandRow {
  brand: string;
  suppliers: string[];
  depletions_cases: number | null;
  previous_depletions_cases: number | null;
  depletion_change_pct: number | null;
  distribution_points: number;
  previous_distribution_points: number;
  accounts_gained: string[];
  accounts_lost: string[];
  territories: Territory[];
}

interface ReviewResponse extends AdvisoryFields {
  quarter: string;
  quarter_complete: boolean;
  supplier: string | null;
  brands: BrandRow[];
  markdown: string;
  csv: string;
  basis: DataBasis;
}

function quarterOptions(): { value: string; label: string }[] {
  const now = new Date();
  let year = now.getFullYear();
  let quarter = Math.floor(now.getMonth() / 3) + 1;
  const options = [];
  for (let i = 0; i < 6; i += 1) {
    options.push({ value: `${year}-${quarter}`, label: `${year} Q${quarter}${i === 0 ? ' (so far)' : ''}` });
    quarter -= 1;
    if (quarter === 0) { quarter = 4; year -= 1; }
  }
  return options;
}

export default function SupplierBrandReview() {
  const options = quarterOptions();
  const [period, setPeriod] = useState(options[1].value);
  const [supplierInput, setSupplierInput] = useState('');
  const [supplier, setSupplier] = useState('');
  const [year, quarter] = period.split('-');
  const query = `year=${year}&quarter=${quarter}${supplier ? `&supplier=${encodeURIComponent(supplier)}` : ''}`;
  const { data, error, loading, reload } = useInsight<ReviewResponse>(`/api/insights/supplier-brand-review?${query}`);
  const fileBase = `supplier-review-${year}-Q${quarter}${supplier ? `-${supplier.replace(/[^a-z0-9]+/gi, '-')}` : ''}`;

  return (
    <InsightShell title={meta.title} description={meta.description}>
      <AdvisoryNotice source="connected_data" />
      <form className="flex flex-wrap items-end gap-3 text-sm text-slate-600"
        onSubmit={(e) => { e.preventDefault(); setSupplier(supplierInput.trim()); }}>
        <label>Quarter{' '}
          <select aria-label="Quarter" value={period} onChange={(e) => setPeriod(e.target.value)} className={inputClass}>
            {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>
        </label>
        <label>Supplier (optional){' '}
          <input aria-label="Supplier" value={supplierInput} maxLength={120}
            onChange={(e) => setSupplierInput(e.target.value)} className={inputClass} placeholder="All suppliers" />
        </label>
        <button type="submit" className={buttonClass}>Show</button>
      </form>
      {loading && <LoadingState />}
      {error && <ErrorState message={error} onRetry={reload} />}
      {data && !loading && (
        <>
          <div className="flex gap-2">
            <button type="button" className={buttonClass}
              onClick={() => downloadText(`${fileBase}.md`, data.markdown, 'text/markdown')}>Download report</button>
            <button type="button" className={buttonClass}
              onClick={() => downloadText(`${fileBase}.csv`, data.csv, 'text/csv')}>Download spreadsheet (CSV)</button>
          </div>
          {!data.quarter_complete && <p className="text-xs text-amber-700">This quarter is not over yet: figures are quarter to date.</p>}
          {data.brands.length === 0 ? <p className="text-sm text-slate-500">No sales of these brands in {data.quarter} or the quarter before.</p> : (
            <Table head={['Brand', 'Cases sold', 'vs last quarter', 'Accounts buying', 'New accounts', 'Did not reorder', 'Best states']}>
              {data.brands.map((b) => (
                <tr key={b.brand}>
                  <Cell>
                    <div className="font-semibold">{b.brand}</div>
                    {b.suppliers.length > 0 && <div className="text-xs text-slate-400">{b.suppliers.join(', ')}</div>}
                  </Cell>
                  <Cell right>{qty(b.depletions_cases)}</Cell>
                  <Cell right>{pct(b.depletion_change_pct)}</Cell>
                  <Cell right>{b.distribution_points} (was {b.previous_distribution_points})</Cell>
                  <Cell right>{b.accounts_gained.length}</Cell>
                  <Cell right>{b.accounts_lost.length}</Cell>
                  <Cell>
                    <span className="text-xs">
                      {b.territories.slice(0, 3).map((t) => `${t.state}: ${qty(t.cases)} cs, ${pct(t.coverage_pct)} of accounts`).join('; ')}
                    </span>
                  </Cell>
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
