import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../lib/api';

interface Priority { customer_id: string; customer_name: string; priority: string; collectible_overdue_amount: string | null; disputed_amount: string | null; promise_status: string | null; recommended_action: string | null }
interface Collections { report_status: string; currency?: string; as_of?: string; totals?: { total_overdue?: string; total_collectible_overdue?: string; total_disputed?: string } | null; priorities?: Priority[]; reminder_drafts_enabled?: boolean }
const plain = (text: string | null) => (text ? text.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase()) : '—');
const card = 'rounded-2xl border border-[#3d4a68] bg-[#151f35] p-5';

/** Who to call about late invoices, and reminder drafts that wait for approval. */
export function CollectionsPanel({ currency }: { currency: string }) {
  const [data, setData] = useState<Collections | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [language, setLanguage] = useState<'en' | 'es'>('en');
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => {
    setData(null); setError(null);
    api.get<Collections>(`/api/finance/planning/ar/collections${currency.length === 3 ? `?currency=${currency}` : ''}`).then(setData).catch(() => setError('Late invoices could not be read, or are not part of your role. This does not mean nobody owes you.'));
  }, [currency]);
  useEffect(() => { load(); }, [load]);
  const draft = () => {
    setMessage(null); setError(null);
    api.post<{ created: unknown[]; skipped: unknown[] }>('/api/finance/planning/ar/reminder-drafts', { language, customer_ids: [...picked], ...(currency.length === 3 ? { currency } : {}) })
      .then((r) => { setPicked(new Set()); setMessage(`${r.created.length} reminders written and waiting for approval${r.skipped.length ? `; ${r.skipped.length} left out (not late enough, promised to pay, or already waiting)` : ''}. Nothing was sent.`); })
      .catch((e) => setError(e instanceof Error ? e.message : 'The reminders could not be written.'));
  };
  if (error && !data) return <div role="alert" className="rounded-xl border border-[#916a37] bg-[#3a2a24] p-4 text-[#fce7c2]">{error}</div>;
  if (!data) return <p role="status">Reading your QuickBooks…</p>;
  if (data.report_status === 'unavailable') return <p role="status" className={card}>Confirm your QuickBooks currency above, or in Company Setup under Money, to see amounts.</p>;
  const rows = data.priorities ?? [];
  return (
    <section className={card} aria-label="Late invoices">
      <p className="mb-3 text-sm text-[#cbd5e9]">Late: {data.currency} {data.totals?.total_overdue ?? '—'}. You can collect now: {data.currency} {data.totals?.total_collectible_overdue ?? '—'}. In dispute: {data.currency} {data.totals?.total_disputed ?? '—'}. As of {data.as_of}, from QuickBooks.</p>
      {error && <p role="alert" className="mb-2 text-sm text-red-300">{error}</p>}
      {message && <p role="status" className="mb-2 text-sm text-emerald-300">{message} <Link className="underline" to="/inbox">Open the approval inbox</Link></p>}
      {rows.length === 0 ? <p className="text-sm text-[#a9b7cf]">Nobody is late.</p> : (
        <div className="overflow-x-auto"><table className="w-full text-left text-sm"><thead><tr className="text-xs text-[#a7b6cf]">{[...(data.reminder_drafts_enabled ? [' '] : []), 'Customer', 'Urgency', 'To collect', 'Next step'].map((h) => <th key={h} className="px-3 py-2">{h}</th>)}</tr></thead>
          <tbody>{rows.map((r) => <tr key={r.customer_id} className="border-t border-[#2b3753]">
            {data.reminder_drafts_enabled && <td className="px-3 py-2"><input type="checkbox" aria-label={`Remind ${r.customer_name}`} checked={picked.has(r.customer_id)} onChange={() => setPicked((s) => { const n = new Set(s); if (!n.delete(r.customer_id)) n.add(r.customer_id); return n; })} /></td>}
            <td className="px-3 py-2">{r.customer_name}</td><td className="px-3 py-2">{plain(r.priority)}</td><td className="px-3 py-2">{r.collectible_overdue_amount ?? '—'}</td><td className="px-3 py-2">{plain(r.recommended_action)}</td></tr>)}</tbody></table></div>
      )}
      {data.reminder_drafts_enabled && rows.length > 0 && <div className="mt-3 flex flex-wrap items-center gap-2 text-sm">
        <select aria-label="Reminder language" className="rounded border border-[#3d4a68] bg-[#151f35] px-2 py-1 text-white" value={language} onChange={(e) => setLanguage(e.target.value as 'en' | 'es')}><option value="en">English</option><option value="es">Spanish</option></select>
        <button type="button" disabled={picked.size === 0} onClick={draft} className="rounded-full bg-[#e9c787] px-4 py-1.5 text-[#0e1527] disabled:opacity-50">Write reminders for {picked.size}</button></div>}
      {data.reminder_drafts_enabled === false && <p className="mt-3 text-xs text-[#a9b7cf]">Writing reminders is switched off on this server.</p>}
    </section>
  );
}
