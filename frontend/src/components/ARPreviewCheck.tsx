import { useState } from 'react';
import { Loader2 } from 'lucide-react';
import { api, type ARPaymentPreviewV1 } from '../lib/api';

/**
 * Owner-only staging acceptance check. Calls the read-only QBO sandbox AR
 * preview, which returns counts only (never amounts or customer details).
 * The backend returns 404 unless staging + the preview flag are enabled.
 */
const STATUS_TEXT: Record<ARPaymentPreviewV1['status'], string> = {
  aligned_not_certified: 'Invoices and payments line up (not an accounting certification)',
  variance_detected: 'Some invoices and payments do not add up — review in QuickBooks',
  not_assessed: 'Could not confirm a complete read of QuickBooks, so no counts are shown',
};

function errorText(err: unknown): string {
  const msg = err instanceof Error ? err.message : '';
  if (msg.includes('HTTP 404')) return 'This check is not switched on for this server.';
  if (msg.includes('HTTP 403')) return 'Only the company owner can run this check.';
  if (msg.includes('HTTP 429')) return 'Please wait a minute before running the check again.';
  return 'QuickBooks could not be read right now. Nothing was changed. Try again shortly.';
}

export function ARPreviewCheck() {
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<ARPaymentPreviewV1 | null>(null);
  const [error, setError] = useState<string | null>(null);

  const run = async () => {
    setLoading(true);
    setError(null);
    setResult(null);
    try {
      setResult(await api.finance.arPaymentPreview());
    } catch (err) {
      setError(errorText(err));
    } finally {
      setLoading(false);
    }
  };

  const rows: [string, number | null][] = result ? [
    ['Invoices in QuickBooks (all, paid and unpaid)', result.invoice_count],
    ['Invoices with a payment linked', result.linked_invoice_count],
    ['Partially paid invoices', result.partially_paid_invoice_count],
    ['Invoices where payments do not add up', result.variance_invoice_count],
    ['Payments not applied to any invoice', result.unapplied_payment_count],
    ['Credit memos in QuickBooks', result.credit_memo_count ?? null],
  ] : [];

  return (
    <div className="py-4 border-b border-slate-100" data-testid="ar-preview-check">
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="text-sm font-semibold text-slate-900">Receivables check (staging test)</p>
          <p className="text-xs text-slate-500 mt-0.5">
            Reads your QuickBooks sandbox and counts invoices and payments. Read-only — it never changes QuickBooks.
          </p>
        </div>
        <button
          type="button"
          onClick={run}
          disabled={loading}
          className="shrink-0 inline-flex items-center gap-1 rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-60"
        >
          {loading && <Loader2 size={12} className="animate-spin" />}
          {loading ? 'Checking…' : 'Run receivables check'}
        </button>
      </div>
      {error && (
        <p role="alert" className="mt-3 rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">{error}</p>
      )}
      {result && (
        <div className="mt-3 rounded-lg border border-slate-100 bg-slate-50 p-3 text-xs text-slate-700">
          <p className="font-semibold text-slate-900">{STATUS_TEXT[result.status]}</p>
          <p className="mt-0.5 text-slate-500">As of {result.as_of}</p>
          <dl className="mt-2 space-y-1">
            {rows.map(([label, value]) => (
              <div key={label} className="flex justify-between gap-3">
                <dt>{label}</dt>
                <dd className="font-mono font-semibold">{value === null ? '—' : value}</dd>
              </div>
            ))}
          </dl>
        </div>
      )}
    </div>
  );
}
