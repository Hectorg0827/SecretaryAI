import { useState } from 'react';
import type { InsightMeta } from '../registry';
import { api } from '../../../lib/api';
import { AdvisoryNotice, ErrorState, InsightShell, LoadingState, useInsight, type AdvisoryFields } from '../ui';
import { Badge, BasisNote, Cell, Table, inputClass, pct, qty, type DataBasis } from '../brandPortfolio';

export const meta: InsightMeta = {
  slug: 'supplier-scorecards',
  title: 'Supplier scorecards',
  description: 'How each supplier really performs from your purchase orders and receiving: on time, complete, undamaged, and price changes.',
  group: 'Supply chain',
  roles: ['owner', 'manager'],
};

interface PriceChange { item: string; first_date: string; first_cost: number | null; latest_date: string; latest_cost: number | null; change_pct: number | null }

interface Card {
  supplier: string;
  purchase_orders: number;
  promised_lead_days: number | null;
  on_time_pct: number | null;
  fill_rate_pct: number | null;
  damage_rate_pct: number | null;
  composite_score: number | null;
  median_lead_days: number | null;
  lead_time_spread_days: number | null;
  price_changes: PriceChange[];
  price_increases: number;
  brands: string[];
  gaps: string[];
}

interface Response extends AdvisoryFields { suppliers: Card[]; basis: DataBasis & { not_scored: string[] } }

function scoreTone(score: number | null) {
  if (score == null) return 'slate' as const;
  return score >= 85 ? 'green' as const : score >= 70 ? 'amber' as const : 'red' as const;
}

function LeadTimeEditor({ card, onSaved }: { card: Card; onSaved: () => void }) {
  const [days, setDays] = useState(card.promised_lead_days?.toString() ?? '');
  const [message, setMessage] = useState<string | null>(null);
  const save = async () => {
    const value = days.trim() === '' ? null : Number(days);
    if (value !== null && (!Number.isInteger(value) || value < 1 || value > 365)) {
      setMessage('Enter whole days between 1 and 365.');
      return;
    }
    try {
      await api.put('/api/insights/supplier-scorecards/profiles', { supplier_ref: card.supplier, promised_lead_days: value });
      setMessage('Saved');
      onSaved();
    } catch (err) {
      setMessage(err instanceof Error ? err.message : 'Could not save');
    }
  };
  return (
    <span className="inline-flex items-center gap-1">
      <input aria-label={`Promised days for ${card.supplier}`} value={days} onChange={(e) => setDays(e.target.value)}
        className={`${inputClass} w-16`} inputMode="numeric" />
      <button type="button" className="text-xs underline" onClick={save}>Save</button>
      {message && <span className="text-xs text-slate-500">{message}</span>}
    </span>
  );
}

export default function SupplierScorecards() {
  const { data, error, loading, reload } = useInsight<Response>('/api/insights/supplier-scorecards');
  return (
    <InsightShell title={meta.title} description={meta.description}>
      <AdvisoryNotice source="connected_data" />
      <p className="text-xs text-slate-500">
        On time is measured against the lead time each supplier promised. Enter it below to score on-time delivery.
        Answering emails or quotes is not recorded anywhere, so it is not scored.
      </p>
      {loading && <LoadingState />}
      {error && <ErrorState message={error} onRetry={reload} />}
      {data && !loading && (
        <>
          {data.suppliers.length === 0 ? <p className="text-sm text-slate-500">No purchase orders recorded yet.</p> : (
            <Table head={['Supplier', 'Score', 'On time', 'Complete', 'Damaged', 'Typical lead time', 'Price changes', 'Promised days']}>
              {data.suppliers.map((c) => (
                <tr key={c.supplier}>
                  <Cell>
                    <div className="font-semibold">{c.supplier}</div>
                    <div className="text-xs text-slate-400">{c.purchase_orders} PO(s){c.brands.length ? ` · ${c.brands.join(', ')}` : ''}</div>
                  </Cell>
                  <Cell><Badge tone={scoreTone(c.composite_score)}>{c.composite_score == null ? 'Not enough data' : `${c.composite_score}/100`}</Badge></Cell>
                  <Cell right>{pct(c.on_time_pct)}</Cell>
                  <Cell right>{pct(c.fill_rate_pct)}</Cell>
                  <Cell right>{pct(c.damage_rate_pct)}</Cell>
                  <Cell right>
                    {c.median_lead_days == null ? '—' : `${qty(c.median_lead_days)} days`}
                    {c.lead_time_spread_days != null && <div className="text-xs text-slate-400">varies by {qty(c.lead_time_spread_days)} days</div>}
                  </Cell>
                  <Cell>
                    <span className="text-xs">
                      {c.price_changes.length === 0 ? 'None' : c.price_changes.slice(0, 3)
                        .map((p) => `${p.item}: ${p.change_pct != null && p.change_pct > 0 ? '+' : ''}${pct(p.change_pct)}`).join('; ')}
                    </span>
                  </Cell>
                  <Cell><LeadTimeEditor card={c} onSaved={reload} /></Cell>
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
