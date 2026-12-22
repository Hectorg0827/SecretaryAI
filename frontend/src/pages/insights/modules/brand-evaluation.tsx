import { useState, type FormEvent } from 'react';
import type { InsightMeta } from '../registry';
import { api } from '../../../lib/api';
import { AdvisoryNotice, ErrorState, InsightShell, type AdvisoryFields } from '../ui';
import { Badge, BasisNote, Cell, Table, buttonClass, inputClass, type DataBasis } from '../brandPortfolio';

export const meta: InsightMeta = {
  slug: 'brand-evaluation',
  title: 'Should we take on this brand?',
  description: 'Score a new brand or supplier: fit with your range, margin, market readiness, competition and supplier reliability.',
  group: 'Growth',
  roles: ['owner', 'manager'],
};

type Decision = 'accept' | 'develop' | 'pass';

interface Factor { score: number | null; why: string; weight: number | null }

interface Result extends AdvisoryFields {
  candidate: string;
  decision: Decision;
  decision_reason: string;
  total_score: number | null;
  factors: Record<string, Factor>;
  supplier_history: string;
  saved: boolean;
  basis: DataBasis;
}

const DECISION: Record<Decision, { label: string; tone: 'green' | 'amber' | 'red' }> = {
  accept: { label: 'Accept', tone: 'green' }, develop: { label: 'Develop first', tone: 'amber' }, pass: { label: 'Pass', tone: 'red' },
};
const FACTORS: Record<string, string> = {
  portfolio_fit: 'Fit with your range', margin: 'Margin', market_readiness: 'Ready to sell',
  competition: 'Competition', supplier_reliability: 'Supplier reliability',
};
const READINESS: [string, string][] = [
  ['label_approved', 'Label approval (COLA) in hand'], ['state_registrations_ready', 'Registered in your states'],
  ['samples_available', 'Samples available'], ['supplier_marketing_support', 'Supplier marketing support'],
  ['pricing_confirmed', 'Price list confirmed in writing'],
];

export default function BrandEvaluation() {
  const [form, setForm] = useState({ candidate_name: '', group: '', supplier_ref: '', landed_cost_per_case: '',
    planned_price_per_case: '', competitor_count: '0' });
  const [ready, setReady] = useState<Record<string, boolean>>({});
  const [result, setResult] = useState<Result | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const run = async (save: boolean) => {
    setBusy(true);
    setError(null);
    try {
      setResult(await api.post<Result>('/api/insights/brand-evaluation/evaluate', {
        candidate_name: form.candidate_name, group: form.group, supplier_ref: form.supplier_ref.trim() || null,
        landed_cost_per_case: Number(form.landed_cost_per_case), planned_price_per_case: Number(form.planned_price_per_case),
        competitor_count: Number(form.competitor_count) || 0, readiness: ready, save,
      }));
    } catch (err) {
      setResult(null);
      setError(err instanceof Error ? err.message : 'The evaluation is unavailable right now.');
    } finally {
      setBusy(false);
    }
  };
  const submit = (e: FormEvent) => { e.preventDefault(); void run(false); };
  const set = (key: string, value: string) => setForm((f) => ({ ...f, [key]: value }));

  return (
    <InsightShell title={meta.title} description={meta.description}>
      <AdvisoryNotice source="user_supplied" />
      <form onSubmit={submit} className="rounded-xl border border-slate-200 bg-white p-4 grid gap-3 sm:grid-cols-3 text-sm text-slate-600">
        <label>Brand name<input required aria-label="Brand name" maxLength={120} value={form.candidate_name} onChange={(e) => set('candidate_name', e.target.value)} className={`${inputClass} w-full`} /></label>
        <label>Group it fits in (e.g. Tequila)<input required aria-label="Group" maxLength={80} value={form.group} onChange={(e) => set('group', e.target.value)} className={`${inputClass} w-full`} /></label>
        <label>Supplier<input aria-label="Supplier" maxLength={120} value={form.supplier_ref} onChange={(e) => set('supplier_ref', e.target.value)} className={`${inputClass} w-full`} /></label>
        <label>Landed cost per case ($)<input required aria-label="Landed cost per case" inputMode="decimal" value={form.landed_cost_per_case} onChange={(e) => set('landed_cost_per_case', e.target.value)} className={`${inputClass} w-full`} /></label>
        <label>Your selling price per case ($)<input required aria-label="Selling price per case" inputMode="decimal" value={form.planned_price_per_case} onChange={(e) => set('planned_price_per_case', e.target.value)} className={`${inputClass} w-full`} /></label>
        <label>Similar brands already in your accounts<input aria-label="Competitors" inputMode="numeric" value={form.competitor_count} onChange={(e) => set('competitor_count', e.target.value)} className={`${inputClass} w-full`} /></label>
        <fieldset className="sm:col-span-3 flex flex-wrap gap-4">
          {READINESS.map(([key, label]) => (
            <label key={key} className="flex items-center gap-1">
              <input type="checkbox" checked={Boolean(ready[key])} onChange={(e) => setReady((r) => ({ ...r, [key]: e.target.checked }))} />
              {label}
            </label>
          ))}
        </fieldset>
        <div className="sm:col-span-3 flex gap-2">
          <button type="submit" disabled={busy} className={buttonClass}>Score it</button>
          <button type="button" disabled={busy} className={buttonClass} onClick={() => void run(true)}>Score and save</button>
        </div>
      </form>
      {error && <ErrorState message={error} />}
      {result && (
        <>
          <div className="flex items-center gap-3">
            <Badge tone={DECISION[result.decision].tone}>{DECISION[result.decision].label}</Badge>
            <span className="text-lg font-bold">{result.total_score}/100</span>
            <span className="text-sm text-slate-600">{result.decision_reason}</span>
            {result.saved && <span className="text-xs text-slate-500">Saved</span>}
          </div>
          <Table head={['Factor', 'Score', 'Weight', 'Why']}>
            {Object.entries(result.factors).map(([key, f]) => (
              <tr key={key}>
                <Cell>{FACTORS[key] ?? key}</Cell>
                <Cell right>{f.score}</Cell>
                <Cell right>{f.weight == null ? '—' : `${Math.round(f.weight * 100)}%`}</Cell>
                <Cell><span className="text-xs">{f.why}</span></Cell>
              </tr>
            ))}
          </Table>
          <p className="text-xs text-slate-500">{result.supplier_history}</p>
          <BasisNote basis={result.basis} />
        </>
      )}
    </InsightShell>
  );
}
