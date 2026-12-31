import { useState, type FormEvent } from 'react';
import type { InsightMeta } from '../registry';
import { api } from '../../../lib/api';
import { AdvisoryNotice, ErrorState, InsightShell, LoadingState, useInsight, type AdvisoryFields } from '../ui';
import { Badge, BasisNote, Cell, Table, buttonClass, inputClass, money, pct, qty, type DataBasis } from '../brandPortfolio';

export const meta: InsightMeta = {
  slug: 'brand-promotions',
  title: 'Promotions and allowances',
  description: 'Record promotions and depletion allowances and see whether they worked: extra cases, extra profit, cost and return.',
  group: 'Growth',
  roles: ['owner', 'manager'],
};

type Verdict = 'worked' | 'lifted_volume_not_profit' | 'lifted_volume' | 'no_lift' | 'not_measurable';

interface Promotion {
  id: string;
  name: string;
  brand: string | null;
  kind: string;
  start_date: string;
  end_date: string;
  baseline_cases: number | null;
  promo_cases: number | null;
  lift_pct: number | null;
  post_period_change_pct: number | null;
  incremental_gross_profit: number | null;
  distributor_cost: number | null;
  net_return: number | null;
  roi_pct: number | null;
  verdict: Verdict;
  supplier_funded: boolean;
  gaps: string[];
}

interface Response extends AdvisoryFields { promotions: Promotion[]; basis: DataBasis | null }

const VERDICT: Record<Verdict, { label: string; tone: 'green' | 'amber' | 'red' | 'slate' }> = {
  worked: { label: 'Paid off', tone: 'green' },
  lifted_volume_not_profit: { label: 'More cases, not more profit', tone: 'amber' },
  lifted_volume: { label: 'More cases (profit unknown)', tone: 'amber' },
  no_lift: { label: 'No lift', tone: 'red' },
  not_measurable: { label: 'Cannot measure yet', tone: 'slate' },
};

const KINDS = [
  ['depletion_allowance', 'Depletion allowance'], ['price_discount', 'Price discount'], ['display', 'Display'],
  ['sampling', 'Tasting / sampling'], ['advertising', 'Advertising'], ['other', 'Other'],
] as const;

function NewPromotion({ onSaved }: { onSaved: () => void }) {
  const [form, setForm] = useState({ name: '', brand: '', kind: 'depletion_allowance', start_date: '', end_date: '',
    allowance_per_case: '0', fixed_cost: '0', supplier_funded: false });
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (key: string, value: string | boolean) => setForm((f) => ({ ...f, [key]: value }));
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setMessage(null);
    try {
      await api.post('/api/insights/brand-promotions', {
        ...form, brand: form.brand.trim() || null,
        allowance_per_case: Number(form.allowance_per_case) || 0, fixed_cost: Number(form.fixed_cost) || 0,
      });
      setMessage('Promotion saved.');
      onSaved();
    } catch (err) {
      setMessage(err instanceof Error ? err.message : 'Could not save the promotion.');
    } finally {
      setBusy(false);
    }
  };
  return (
    <form onSubmit={submit} className="rounded-xl border border-slate-200 bg-white p-4 grid gap-3 sm:grid-cols-4 text-sm text-slate-600">
      <label className="sm:col-span-2">Name<input required aria-label="Name" maxLength={120} value={form.name} onChange={(e) => set('name', e.target.value)} className={`${inputClass} w-full`} /></label>
      <label>Brand<input required aria-label="Brand" maxLength={80} value={form.brand} onChange={(e) => set('brand', e.target.value)} className={`${inputClass} w-full`} /></label>
      <label>Type
        <select aria-label="Type" value={form.kind} onChange={(e) => set('kind', e.target.value)} className={`${inputClass} w-full`}>
          {KINDS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
      </label>
      <label>Starts<input required type="date" aria-label="Starts" value={form.start_date} onChange={(e) => set('start_date', e.target.value)} className={`${inputClass} w-full`} /></label>
      <label>Ends<input required type="date" aria-label="Ends" value={form.end_date} onChange={(e) => set('end_date', e.target.value)} className={`${inputClass} w-full`} /></label>
      <label>Allowance per case ($)<input aria-label="Allowance per case" inputMode="decimal" value={form.allowance_per_case} onChange={(e) => set('allowance_per_case', e.target.value)} className={`${inputClass} w-full`} /></label>
      <label>Other costs ($)<input aria-label="Other costs" inputMode="decimal" value={form.fixed_cost} onChange={(e) => set('fixed_cost', e.target.value)} className={`${inputClass} w-full`} /></label>
      <label className="sm:col-span-2 flex items-center gap-2">
        <input type="checkbox" checked={form.supplier_funded} onChange={(e) => set('supplier_funded', e.target.checked)} />
        The supplier pays the allowance back
      </label>
      <div className="sm:col-span-2 flex items-center gap-3">
        <button type="submit" disabled={busy} className={buttonClass}>Save promotion</button>
        {message && <span role="status" className="text-xs">{message}</span>}
      </div>
    </form>
  );
}

export default function BrandPromotions() {
  const { data, error, loading, reload } = useInsight<Response>('/api/insights/brand-promotions');
  const cancel = async (id: string) => {
    try {
      await api.post(`/api/insights/brand-promotions/${id}/cancel`, {});
      reload();
    } catch {
      reload();
    }
  };
  return (
    <InsightShell title={meta.title} description={meta.description}>
      <AdvisoryNotice source="connected_data" />
      <NewPromotion onSaved={reload} />
      {loading && <LoadingState />}
      {error && <ErrorState message={error} onRetry={reload} />}
      {data && !loading && (
        <>
          {data.promotions.length === 0 ? <p className="text-sm text-slate-500">No promotions recorded yet.</p> : (
            <Table head={['Promotion', 'Result', 'Cases (before → during)', 'Lift', 'After', 'Extra profit', 'Cost to you', 'Return', '']}>
              {data.promotions.map((p) => (
                <tr key={p.id}>
                  <Cell>
                    <div className="font-semibold">{p.name}</div>
                    <div className="text-xs text-slate-400">{p.brand} · {p.start_date} to {p.end_date}</div>
                  </Cell>
                  <Cell><Badge tone={VERDICT[p.verdict].tone}>{VERDICT[p.verdict].label}</Badge></Cell>
                  <Cell right>{qty(p.baseline_cases)} → {qty(p.promo_cases)}</Cell>
                  <Cell right>{pct(p.lift_pct)}</Cell>
                  <Cell right>{pct(p.post_period_change_pct)}</Cell>
                  <Cell right>{money(p.incremental_gross_profit)}</Cell>
                  <Cell right>{money(p.distributor_cost)}{p.supplier_funded ? ' (supplier-funded allowance)' : ''}</Cell>
                  <Cell right>{money(p.net_return)}</Cell>
                  <Cell><button type="button" className="text-xs underline" onClick={() => cancel(p.id)}>Cancel</button></Cell>
                </tr>
              ))}
            </Table>
          )}
          <p className="text-xs text-slate-500">
            Lift compares the promotion with the same number of days just before it. “After” shows whether sales dipped
            once it ended (customers stocking up).
          </p>
          <BasisNote basis={data.basis} />
        </>
      )}
    </InsightShell>
  );
}
