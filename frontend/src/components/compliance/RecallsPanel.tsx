import React, { useCallback, useEffect, useState } from 'react';
import { ProductPicker } from '../ui/Picker';
import {
  complianceDepartmentApi as dept, type Recall, type RecallEvent, type RecallStatus,
} from '../../lib/complianceDepartmentApi';
import { useAuth } from '../../hooks/useAuth';

const STATUS_TEXT: Record<RecallStatus, string> = {
  open: 'Open', investigating: 'Investigating', notifying: 'Notifying customers',
  retrieving: 'Getting product back', closed: 'Closed',
};
const NEXT: Partial<Record<RecallStatus, RecallStatus>> = {
  open: 'investigating', investigating: 'notifying', notifying: 'retrieving',
};
const SEVERITY_TEXT: Record<Recall['severity'], string> = {
  undetermined: 'Not decided yet', low: 'Low', medium: 'Medium', high: 'High',
};
const INPUT = 'mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-normal';
const PRIMARY = 'rounded-lg bg-blue-600 px-3 py-2 text-sm font-medium text-white disabled:opacity-50';
const SECONDARY = 'rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-700 disabled:opacity-50';

function errorText(err: unknown): string {
  return err instanceof Error && err.message ? err.message : 'That did not work. Refresh and check before trying again.';
}

function StartRecall({ onStarted }: { onStarted: (recall: Recall) => void }) {
  const blank = { sku: '', lot_code: '', reason: '', severity: 'undetermined' };
  const [form, setForm] = useState(blank);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const set = (key: keyof typeof blank) =>
    (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) => setForm({ ...form, [key]: e.target.value });

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      const saved = await dept.openRecall({
        ...form, sku: form.sku.trim(), lot_code: form.lot_code.trim(), reason: form.reason.trim() });
      setForm(blank);
      onStarted(saved);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="space-y-3 rounded-xl border border-slate-200 bg-white p-4">
      <h3 className="text-sm font-semibold text-slate-900">Start a recall</h3>
      <div className="grid gap-3 sm:grid-cols-3">
        <div className="text-xs font-medium text-slate-700">Product
          <ProductPicker required className="w-full" value={form.sku} onPick={(p) => setForm({ ...form, sku: p?.id ?? '' })} />
        </div>
        <label className="text-xs font-medium text-slate-700">Lot number
          <input required maxLength={80} aria-label="Lot number" className={INPUT} value={form.lot_code} onChange={set('lot_code')} />
        </label>
        <label className="text-xs font-medium text-slate-700">How serious
          <select aria-label="How serious" className={INPUT} value={form.severity} onChange={set('severity')}>
            {Object.entries(SEVERITY_TEXT).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
      </div>
      <label className="block text-xs font-medium text-slate-700">What is wrong
        <textarea required minLength={5} maxLength={2000} rows={2} aria-label="What is wrong" className={INPUT}
          value={form.reason} onChange={set('reason')} />
      </label>
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
      <button type="submit" disabled={busy || form.reason.trim().length < 5} className={PRIMARY}>
        {busy ? 'Starting…' : 'Start recall'}
      </button>
    </form>
  );
}

function RecallCard({ recall, canManage, onChange }: {
  recall: Recall; canManage: boolean; onChange: (recall: Recall) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [closing, setClosing] = useState(false);
  const [summary, setSummary] = useState('');
  const [history, setHistory] = useState<RecallEvent[] | null>(null);
  const next = NEXT[recall.status];
  const editable = canManage && recall.status !== 'closed';
  const { traceability_connected: traced, shipments = [] } = recall.affected ?? {};

  const run = async (work: () => Promise<Recall>) => {
    setBusy(true);
    setError('');
    try {
      onChange(await work());
      setHistory(null);
      setClosing(false);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };
  const showHistory = async () => {
    if (history) { setHistory(null); return; }
    setError('');
    try {
      setHistory((await dept.recallHistory(recall.id)).events);
    } catch (err) {
      setError(errorText(err));
    }
  };

  return (
    <article className="space-y-3 rounded-xl border border-slate-200 bg-white p-4" aria-label={`Recall ${recall.sku} lot ${recall.lot_code}`}>
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-sm font-semibold text-slate-900">{recall.sku}, lot {recall.lot_code}</h3>
        <span className={`rounded px-2 py-0.5 text-xs ${recall.status === 'closed' ? 'bg-slate-100 text-slate-700' : 'bg-red-50 text-red-700'}`}>
          {STATUS_TEXT[recall.status]}
        </span>
        <span className="text-xs text-slate-500">
          Severity: {SEVERITY_TEXT[recall.severity]}. Started {new Date(recall.opened_at).toLocaleDateString()}
        </span>
      </div>
      <p className="whitespace-pre-wrap text-sm text-slate-700">{recall.reason}</p>

      <div className="text-sm text-slate-700">
        <h4 className="font-medium">Who received it when the recall started</h4>
        {!traced ? (
          <p className="mt-1 rounded-lg border border-amber-200 bg-amber-50 p-3 text-amber-900">
            Your lot records do not show this lot, so the app cannot say who received it. Check invoices and delivery papers.
          </p>
        ) : shipments.length === 0 ? (
          <p className="mt-1">The lot was received, and your lot records show no sales of it.</p>
        ) : (
          <ul className="mt-1 list-disc pl-5">
            {shipments.map((s, i) => (
              <li key={i}>{s.customer_name || s.customer_id}: {s.quantity_cases} cases, invoice {s.invoice_ref}, {s.shipped_on}</li>
            ))}
          </ul>
        )}
      </div>

      <fieldset className="space-y-1 text-sm text-slate-700" disabled={!editable || busy}>
        <legend className="font-medium">Checklist</legend>
        {recall.steps.map((step, i) => (
          <label key={step.label} className="flex items-start gap-2">
            <input type="checkbox" className="mt-1" checked={step.done}
              onChange={() => void run(() => dept.recallStep(recall.id, { step: i, done: !step.done }))} />
            {step.label}
          </label>
        ))}
      </fieldset>

      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
      {closing && editable && (
        <label className="block text-xs font-medium text-slate-700">What happened and what was done
          <textarea rows={2} maxLength={2000} aria-label="Closing summary" className={INPUT} value={summary}
            onChange={(e) => setSummary(e.target.value)} />
        </label>
      )}
      <div className="flex flex-wrap gap-2">
        {editable && !closing && next && (
          <button type="button" disabled={busy} className={PRIMARY}
            onClick={() => void run(() => dept.recallStatus(recall.id, { status: next, note: '' }))}>
            Move to: {STATUS_TEXT[next]}
          </button>
        )}
        {editable && !closing && (
          <button type="button" disabled={busy} className={SECONDARY} onClick={() => setClosing(true)}>Close recall</button>
        )}
        {editable && closing && (
          <>
            <button type="button" disabled={busy || summary.trim().length < 10} className={PRIMARY}
              onClick={() => void run(() => dept.recallStatus(recall.id, { status: 'closed', note: summary.trim() }))}>
              Save summary and close
            </button>
            <button type="button" disabled={busy} className={SECONDARY} onClick={() => setClosing(false)}>Keep it open</button>
          </>
        )}
        <button type="button" className={SECONDARY} onClick={() => void showHistory()}>{history ? 'Hide history' : 'Show history'}</button>
      </div>
      {history && (
        <ul className="space-y-1 text-xs text-slate-600">
          {history.map((ev, i) => (
            <li key={i}>
              {new Date(ev.created_at).toLocaleString()}: {ev.event_type === 'step_done' ? 'Step done'
                : ev.event_type === 'step_reopened' ? 'Step reopened'
                  : STATUS_TEXT[ev.to_status as RecallStatus] ?? ev.event_type}{ev.note && `. ${ev.note}`}
            </li>
          ))}
        </ul>
      )}
    </article>
  );
}

/** Product recalls: a record and checklist for people. Nothing is sent to anyone. */
export function RecallsPanel() {
  const { role } = useAuth();
  const canManage = role === 'owner' || role === 'manager';
  const [recalls, setRecalls] = useState<Recall[] | null>(null);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    setError('');
    try {
      const reply = await dept.recalls();
      if (!Array.isArray(reply?.recalls)) throw new Error('Recalls could not be loaded');
      setRecalls([...reply.recalls].sort((a, b) =>
        Number(a.status === 'closed') - Number(b.status === 'closed') || b.opened_at.localeCompare(a.opened_at)));
    } catch (err) {
      setRecalls(null);
      setError(errorText(err));
    }
  }, []);
  useEffect(() => { void load(); }, [load]);

  return (
    <section className="space-y-4 p-4 sm:p-6" aria-label="Product recalls">
      <p className="text-sm text-slate-600">
        Record a recall, see which customers received the lot, and track the work. Nothing is sent to customers or regulators from here.
      </p>
      {canManage && <StartRecall onStarted={(saved) => setRecalls((old) => [saved, ...(old ?? [])])} />}
      {error ? (
        <div role="alert" className="text-sm text-red-700">
          {error} <button type="button" className="underline" onClick={() => void load()}>Try again</button>
        </div>
      ) : !recalls ? <p className="text-sm text-slate-500">Loading recalls…</p>
        : recalls.length === 0 ? <p className="text-sm text-slate-500">No recalls have been recorded.</p>
          : recalls.map((recall) => (
            <RecallCard key={recall.id} recall={recall} canManage={canManage}
              onChange={(saved) => setRecalls((old) => (old ?? []).map((r) => (r.id === saved.id ? saved : r)))} />
          ))}
    </section>
  );
}
