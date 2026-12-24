import { useCallback, useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../lib/api';
import { tl, useT } from '../lib/i18n';

interface Priority { customer_id: string; customer_name: string; priority: string; collectible_overdue_amount: string | null; disputed_amount: string | null; promise_status: string | null; recommended_action: string | null }
interface Collections { report_status: string; currency?: string; as_of?: string; totals?: { total_overdue?: string; total_collectible_overdue?: string; total_disputed?: string } | null; priorities?: Priority[]; reminder_drafts_enabled?: boolean }
const PLAIN_ES: Record<string, string> = {
  high: 'Alta', medium: 'Media', low: 'Baja', urgent: 'Urgente', critical: 'Crítica', none: 'Ninguna',
};
const plain = (text: string | null) => (text ? tl('', PLAIN_ES[text] ?? '') || text.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase()) : '—');
const card = 'rounded-2xl border border-[#3d4a68] bg-[#151f35] p-5';

/** Who to call about late invoices, and reminder drafts that wait for approval. */
export function CollectionsPanel({ currency }: { currency: string }) {
  useT();
  const [data, setData] = useState<Collections | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [language, setLanguage] = useState<'en' | 'es'>('en');
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => {
    setData(null); setError(null);
    api.get<Collections>(`/api/finance/planning/ar/collections${currency.length === 3 ? `?currency=${currency}` : ''}`).then(setData).catch(() => setError(tl('Late invoices could not be read, or are not part of your role. This does not mean nobody owes you.', 'No se pudieron leer las facturas vencidas, o no son parte de su puesto. Esto no significa que nadie le deba.')));
  }, [currency]);
  useEffect(() => { load(); }, [load]);
  const draft = () => {
    setMessage(null); setError(null);
    api.post<{ created: unknown[]; skipped: unknown[] }>('/api/finance/planning/ar/reminder-drafts', { language, customer_ids: [...picked], ...(currency.length === 3 ? { currency } : {}) })
      .then((r) => { setPicked(new Set()); setMessage(tl(
        `${r.created.length} reminders written and waiting for approval${r.skipped.length ? `; ${r.skipped.length} left out (not late enough, promised to pay, or already waiting)` : ''}. Nothing was sent.`,
        `${r.created.length} recordatorios escritos y en espera de aprobación${r.skipped.length ? `; ${r.skipped.length} omitidos (poco atraso, prometió pagar o ya hay uno en espera)` : ''}. No se envió nada.`)); })
      .catch((e) => setError(e instanceof Error ? e.message : tl('The reminders could not be written.', 'No se pudieron escribir los recordatorios.')));
  };
  if (error && !data) return <div role="alert" className="rounded-xl border border-[#916a37] bg-[#3a2a24] p-4 text-[#fce7c2]">{error}</div>;
  if (!data) return <p role="status">{tl('Reading your QuickBooks…', 'Leyendo su QuickBooks…')}</p>;
  if (data.report_status === 'unavailable') return <p role="status" className={card}>{tl('Confirm your QuickBooks currency above, or in Company Setup under Money, to see amounts.', 'Confirme la moneda de su QuickBooks arriba, o en Configuración de la empresa, en Dinero, para ver los montos.')}</p>;
  const rows = data.priorities ?? [];
  return (
    <section className={card} aria-label={tl('Late invoices', 'Facturas vencidas')}>
      <p className="mb-3 text-sm text-[#cbd5e9]">{tl('Late', 'Vencido')}: {data.currency} {data.totals?.total_overdue ?? '—'}. {tl('You can collect now', 'Puede cobrar ahora')}: {data.currency} {data.totals?.total_collectible_overdue ?? '—'}. {tl('In dispute', 'En disputa')}: {data.currency} {data.totals?.total_disputed ?? '—'}. {tl(`As of ${data.as_of}, from QuickBooks.`, `Al ${data.as_of}, según QuickBooks.`)}</p>
      {error && <p role="alert" className="mb-2 text-sm text-red-300">{error}</p>}
      {message && <p role="status" className="mb-2 text-sm text-emerald-300">{message} <Link className="underline" to="/inbox">{tl('Open the approval inbox', 'Abrir la bandeja de aprobaciones')}</Link></p>}
      {rows.length === 0 ? <p className="text-sm text-[#a9b7cf]">{tl('Nobody is late.', 'Nadie está atrasado.')}</p> : (
        <div className="overflow-x-auto"><table className="w-full text-left text-sm"><thead><tr className="text-xs text-[#a7b6cf]">{[...(data.reminder_drafts_enabled ? [' '] : []), tl('Customer', 'Cliente'), tl('Urgency', 'Urgencia'), tl('To collect', 'Por cobrar'), tl('Next step', 'Próximo paso')].map((h) => <th key={h} className="px-3 py-2">{h}</th>)}</tr></thead>
          <tbody>{rows.map((r) => <tr key={r.customer_id} className="border-t border-[#2b3753]">
            {data.reminder_drafts_enabled && <td className="px-3 py-2"><input type="checkbox" aria-label={tl(`Remind ${r.customer_name}`, `Recordar a ${r.customer_name}`)} checked={picked.has(r.customer_id)} onChange={() => setPicked((s) => { const n = new Set(s); if (!n.delete(r.customer_id)) n.add(r.customer_id); return n; })} /></td>}
            <td className="px-3 py-2">{r.customer_name}</td><td className="px-3 py-2">{plain(r.priority)}</td><td className="px-3 py-2">{r.collectible_overdue_amount ?? '—'}</td><td className="px-3 py-2">{plain(r.recommended_action)}</td></tr>)}</tbody></table></div>
      )}
      {data.reminder_drafts_enabled && rows.length > 0 && <div className="mt-3 flex flex-wrap items-center gap-2 text-sm">
        <select aria-label={tl('Reminder language', 'Idioma del recordatorio')} className="rounded border border-[#3d4a68] bg-[#151f35] px-2 py-1 text-white" value={language} onChange={(e) => setLanguage(e.target.value as 'en' | 'es')}><option value="en">{tl('English', 'Inglés')}</option><option value="es">{tl('Spanish', 'Español')}</option></select>
        <button type="button" disabled={picked.size === 0} onClick={draft} className="rounded-full bg-[#e9c787] px-4 py-1.5 text-[#0e1527] disabled:opacity-50">{tl(`Write reminders for ${picked.size}`, `Escribir recordatorios para ${picked.size}`)}</button></div>}
      {data.reminder_drafts_enabled === false && <p className="mt-3 text-xs text-[#a9b7cf]">{tl('Writing reminders is switched off on this server.', 'Los recordatorios están apagados en este servidor.')}</p>}
    </section>
  );
}
