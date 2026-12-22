import { useState } from 'react';
import { api } from '../../../lib/api';
import type { InsightMeta } from '../registry';
import {
  AdvisoryNotice, ErrorState, InsightShell, LoadingState, useInsight, type AdvisoryFields,
} from '../ui';

export const meta: InsightMeta = {
  slug: 'pricing-integrity',
  title: 'Pricing integrity check',
  description: 'Invoice prices compared with your approved price book: under-priced lines, expired or never-ending deals, and dollars given away by account, rep and brand.',
  group: 'Pricing',
  roles: ['owner', 'manager', 'pricing_billbacks'],
};

export type Bucket = { name: string; giveaway: string; lines: number };

export type FlaggedLine = {
  invoice_id: string; invoice_date: string; customer_name: string; sales_rep: string; sku: string;
  classification: string; reason: string; cases: string | null; charged_per_case: string | null;
  reference_per_case: string | null; giveaway: string;
};

export type DealReview = {
  record_id: string; customer_name: string; customer_ref: string; sku: string;
  special_price_per_case: string; starts_on: string; ends_on: string | null; issue: string; age_days: number;
};

export interface PricingIntegrityResponse extends AdvisoryFields {
  days: number;
  lines_checked: number;
  lines_assessed: number;
  not_assessed_reasons: Record<string, number>;
  settings_missing: string[];
  giveaway_needing_action: string;
  giveaway_by_class: Record<string, string>;
  by_account: Bucket[];
  by_rep: Bucket[];
  by_brand: Bucket[];
  flagged_lines: FlaggedLine[];
  deal_reviews: DealReview[];
  coverage_complete: boolean;
}

const CLASS_LABEL: Record<string, string> = {
  under_price: 'Below price book',
  expired_deal_still_used: 'Expired deal still used',
  stale_open_deal: 'Old deal with no end date',
  authorized_special: 'Current special price',
};

const ISSUE_LABEL: Record<string, string> = {
  open_ended_deal_older_than_limit: 'No end date and older than your limit',
  past_end_date_still_marked_active: 'Past its end date but still marked active',
};

export function dollars(value: string | null | undefined): string {
  if (value === null || value === undefined) return '—';
  const [whole, cents = '00'] = value.split('.');
  const negative = whole.startsWith('-');
  const digits = negative ? whole.slice(1) : whole;
  return `${negative ? '-' : ''}$${digits.replace(/\B(?=(\d{3})+(?!\d))/g, ',')}.${cents.padEnd(2, '0').slice(0, 2)}`;
}

export function BucketTable({ label, rows }: { label: string; rows: Bucket[] }) {
  return (
    <section aria-label={label} className="rounded-xl border border-slate-200 bg-white">
      <h2 className="px-3 pt-3 text-sm font-semibold text-slate-800">{label}</h2>
      {rows.length === 0 ? <p className="p-3 text-sm text-slate-500">Nothing given away.</p> : (
        <table className="w-full text-left text-sm">
          <tbody>
            {rows.slice(0, 8).map((row) => (
              <tr key={row.name} className="border-t border-slate-100">
                <td className="p-2">{row.name}</td>
                <td className="p-2 text-right font-semibold">{dollars(row.giveaway)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

function SettingsForm({ onSaved }: { onSaved: () => void }) {
  const [unit, setUnit] = useState('case');
  const [currency, setCurrency] = useState('USD');
  const [message, setMessage] = useState<string | null>(null);
  const save = async (event: React.FormEvent) => {
    event.preventDefault();
    try {
      await api.put('/api/insights/pricing-integrity/settings', {
        invoice_quantity_unit: unit, invoice_currency: currency.toUpperCase(),
      });
      setMessage('Saved.');
      onSaved();
    } catch {
      setMessage('Could not save. Only owners and managers can change these settings.');
    }
  };
  return (
    <form aria-label="Pricing settings" onSubmit={save} className="space-y-2 rounded-lg bg-amber-50 p-4 text-sm text-amber-900">
      <p>Before checking prices, confirm how QuickBooks invoices count quantity and which currency they use.</p>
      <label className="block">Invoice quantity is counted in{' '}
        <select name="invoice_quantity_unit" value={unit} onChange={(e) => setUnit(e.target.value)}>
          <option value="case">cases</option><option value="bottle">bottles</option>
        </select>
      </label>
      <label className="block">Invoice currency{' '}
        <input name="invoice_currency" value={currency} maxLength={3} onChange={(e) => setCurrency(e.target.value)} />
      </label>
      <button type="submit" className="rounded bg-amber-700 px-3 py-1 text-white">Save settings</button>
      {message && <p role="status">{message}</p>}
    </form>
  );
}

export default function PricingIntegrity() {
  const { data, error, loading, reload } = useInsight<PricingIntegrityResponse>('/api/insights/pricing-integrity?days=90');
  return (
    <InsightShell title={meta.title} description={meta.description}>
      <AdvisoryNotice source="connected_data" />
      {loading && <LoadingState label="Checking invoice prices…" />}
      {error && <ErrorState message={error} onRetry={reload} />}
      {data && data.settings_missing.length > 0 && <SettingsForm onSaved={reload} />}
      {data && data.settings_missing.length === 0 && (
        <>
          <div className="grid gap-3 sm:grid-cols-3">
            <div className="rounded-xl border border-red-200 bg-red-50 p-4">
              <div className="text-xs text-red-700">Given away, needs action (last {data.days} days)</div>
              <div className="text-2xl font-bold text-red-800">{dollars(data.giveaway_needing_action)}</div>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-4 text-sm">
              <div>Lines checked: {data.lines_checked}</div>
              <div>Lines assessed: {data.lines_assessed}</div>
            </div>
            <div className="rounded-xl border border-slate-200 bg-white p-4 text-sm">
              {Object.entries(CLASS_LABEL).map(([key, label]) => (
                <div key={key}>{label}: {dollars(data.giveaway_by_class[key])}</div>
              ))}
            </div>
          </div>
          {!data.coverage_complete && (
            <p role="note" className="rounded-lg bg-amber-50 p-3 text-sm text-amber-900">
              Some lines could not be checked, so the total is a minimum:{' '}
              {Object.entries(data.not_assessed_reasons).map(([r, n]) => `${n} × ${r.replace(/_/g, ' ')}`).join(', ')}.
            </p>
          )}
          <div className="grid gap-3 md:grid-cols-3">
            <BucketTable label="By sales rep" rows={data.by_rep} />
            <BucketTable label="By account" rows={data.by_account} />
            <BucketTable label="By brand" rows={data.by_brand} />
          </div>
          <section aria-label="Lines to fix" className="overflow-x-auto rounded-xl border border-slate-200 bg-white">
            <h2 className="px-3 pt-3 text-sm font-semibold text-slate-800">Lines to fix</h2>
            {data.flagged_lines.length === 0 ? <p className="p-3 text-sm text-slate-500">No under-priced lines found.</p> : (
              <table className="w-full text-left text-sm">
                <thead className="bg-slate-50 text-slate-600"><tr>
                  <th className="p-2">Date / invoice</th><th className="p-2">Account / rep</th><th className="p-2">SKU</th>
                  <th className="p-2">Charged / list per case</th><th className="p-2">Problem</th><th className="p-2">Given away</th>
                </tr></thead>
                <tbody>
                  {data.flagged_lines.map((line) => (
                    <tr key={`${line.invoice_id}-${line.sku}-${line.charged_per_case}`} className="border-t border-slate-100">
                      <td className="p-2">{line.invoice_date} · #{line.invoice_id}</td>
                      <td className="p-2">{line.customer_name}<div className="text-xs text-slate-500">{line.sales_rep}</div></td>
                      <td className="p-2">{line.sku}</td>
                      <td className="p-2">{dollars(line.charged_per_case)} / {dollars(line.reference_per_case)}</td>
                      <td className="p-2">{CLASS_LABEL[line.classification] ?? line.classification}</td>
                      <td className="p-2 font-semibold">{dollars(line.giveaway)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>
          {data.deal_reviews.length > 0 && (
            <section aria-label="Special prices to review" className="rounded-xl border border-amber-200 bg-amber-50 p-3 text-sm">
              <h2 className="font-semibold text-amber-900">Special prices to review</h2>
              <ul className="list-disc pl-5">
                {data.deal_reviews.map((deal) => (
                  <li key={deal.record_id}>
                    {deal.customer_name || deal.customer_ref} · {deal.sku} at {dollars(deal.special_price_per_case)} since {deal.starts_on}: {ISSUE_LABEL[deal.issue] ?? deal.issue}
                  </li>
                ))}
              </ul>
            </section>
          )}
          <p className="text-xs text-slate-500">Price corrections are drafts for a person to approve. Nothing is changed in QuickBooks.</p>
        </>
      )}
    </InsightShell>
  );
}
