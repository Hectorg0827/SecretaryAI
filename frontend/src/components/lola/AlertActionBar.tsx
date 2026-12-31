import { useState } from 'react';
import { Link } from 'react-router-dom';
import {
  alertActions, type AlertSource, type SnoozePreset, type TapResult,
} from '../../lib/alertActions';
import { FindingLines } from './FindingLines';
import { localeFor, useT, type TranslationKey } from '../../lib/i18n';

const FIELD_LABELS: Record<string, TranslationKey> = {
  qty: 'alert.field.qty', notes: 'alert.field.notes', to: 'alert.field.to',
  subject: 'alert.field.subject', body: 'alert.field.body',
};

const SNOOZE_OPTIONS: { value: SnoozePreset; label: TranslationKey }[] = [
  { value: '1h', label: 'alert.snooze.1h' },
  { value: '4h', label: 'alert.snooze.4h' },
  { value: 'tomorrow_morning', label: 'alert.snooze.tomorrow_morning' },
  { value: 'next_week', label: 'alert.snooze.next_week' },
];

/**
 * One-tap actions for any Lola alert. "Do it" and "Edit" only create a draft
 * that waits in the approval inbox; nothing is sent from here.
 */
export function AlertActionBar({ source, itemId, onDone, canAct = true }: {
  source: AlertSource;
  itemId: string;
  onDone?: (result: TapResult) => void;
  canAct?: boolean;
}) {
  const { t } = useT();
  const fieldLabel = (field: string) => (FIELD_LABELS[field] ? t(FIELD_LABELS[field]) : field);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<TapResult | null>(null);
  const [error, setError] = useState('');
  const [editing, setEditing] = useState(false);
  const [editFields, setEditFields] = useState<string[]>(['qty']);
  const [editValues, setEditValues] = useState<Record<string, string>>({});
  const [snoozing, setSnoozing] = useState(false);

  const tap = async (action: 'do_it' | 'edit' | 'snooze' | 'tell_me_more' | 'not_relevant',
    extra: { snooze_preset?: SnoozePreset; edited_content?: Record<string, string> } = {}) => {
    setBusy(true);
    setError('');
    try {
      const out = await alertActions.tap({ source, item_id: itemId, action, ...extra });
      setResult(out);
      if (out.status === 'needs_edit') {
        setEditing(true);
        if (out.fields?.length) setEditFields(out.fields);
      } else {
        setEditing(false);
      }
      setSnoozing(false);
      onDone?.(out);
    } catch (err) {
      setError(err instanceof Error ? err.message : t('alert.failed'));
    } finally {
      setBusy(false);
    }
  };

  const button = 'rounded-full border px-2.5 py-1 text-[11px] font-semibold disabled:opacity-50';
  return (
    <div className="mt-2 space-y-2" onClick={(e) => e.stopPropagation()}>
      <div className="flex flex-wrap gap-1.5" role="group" aria-label={t('alert.actions')}>
        {canAct && <button type="button" disabled={busy} onClick={() => void tap('do_it')}
          className={`${button} border-blue-600 bg-blue-600 text-white`}>{t('alert.doIt')}</button>}
        {canAct && <button type="button" disabled={busy} onClick={() => setEditing((v) => !v)}
          className={`${button} border-slate-300 text-slate-700`}>{t('alert.edit')}</button>}
        {source !== 'briefing' && <button type="button" disabled={busy} onClick={() => setSnoozing((v) => !v)}
          className={`${button} border-slate-300 text-slate-700`}>{t('alert.remindLater')}</button>}
        <button type="button" disabled={busy} onClick={() => void tap('tell_me_more')}
          className={`${button} border-slate-300 text-slate-700`}>{t('alert.tellMore')}</button>
        <button type="button" disabled={busy} onClick={() => void tap('not_relevant')}
          className={`${button} border-slate-300 text-slate-500`}>{t('alert.notRelevant')}</button>
      </div>

      {snoozing && <div className="flex flex-wrap gap-1.5" aria-label={t('alert.remindMe')}>
        {SNOOZE_OPTIONS.map((option) => <button key={option.value} type="button" disabled={busy}
          onClick={() => void tap('snooze', { snooze_preset: option.value })}
          className={`${button} border-amber-300 bg-amber-50 text-amber-900`}>{t(option.label)}</button>)}
      </div>}

      {editing && <form className="flex flex-wrap items-center gap-1.5" onSubmit={(e) => {
        e.preventDefault();
        const filled = Object.fromEntries(Object.entries(editValues).filter(([, v]) => v.trim()));
        void tap('edit', { edited_content: filled });
      }}>
        {editFields.map((field) => <label key={field} className="flex min-w-0 flex-1 items-center gap-1 text-[11px] text-slate-600">
          {fieldLabel(field)}
          {field === 'body'
            ? <textarea aria-label={fieldLabel(field)} value={editValues[field] ?? ''}
              onChange={(e) => setEditValues({ ...editValues, [field]: e.target.value })}
              className="min-w-0 flex-1 rounded border border-slate-300 px-2 py-0.5 text-[11px]" />
            : <input aria-label={fieldLabel(field)} value={editValues[field] ?? ''}
              onChange={(e) => setEditValues({ ...editValues, [field]: e.target.value })}
              className="min-w-0 flex-1 rounded border border-slate-300 px-2 py-0.5 text-[11px]" />}
        </label>)}
        <button type="submit" disabled={busy || !editFields.some((f) => (editValues[f] ?? '').trim())}
          className={`${button} border-blue-600 text-blue-700`}>{t('alert.saveDraft')}</button>
      </form>}

      {error && <p role="alert" className="text-[11px] text-red-700">{error}</p>}
      {result && <TapOutcome result={result} />}
    </div>
  );
}

function TapOutcome({ result }: { result: TapResult }) {
  const { t, lang } = useT();
  if (result.explanation) {
    const e = result.explanation;
    return <div className="rounded-lg border border-slate-200 bg-slate-50 p-2 text-[11px] text-slate-700" role="status">
      <FindingLines finding={{
        what_happened: e.summary[0] ?? '', why_it_matters: e.summary[1] ?? '',
        suggested_step: e.summary[2] ?? '', sources: e.sources,
        needs_human_confirmation: e.needs_human_confirmation,
        confirmation_note: e.confirmation_note, official_url: null,
      }} />
      <p className="mt-1">{e.urgency === 'urgent' ? t('alert.urgent') : t('alert.routine')}: {e.urgency_reason}</p>
      <p>{e.relevance.explanation}</p>
      {e.facts.length > 0 && <ul className="mt-1 list-disc pl-4">
        {e.facts.slice(0, 8).map((f) => <li key={f.field}>{f.field.replace(/_/g, ' ')}: {f.value}</li>)}
      </ul>}
      <p className="mt-1 italic">{e.grounding}</p>
    </div>;
  }
  const text = result.status === 'snoozed' && result.snooze_until
    ? t('alert.snoozed', { time: new Date(result.snooze_until).toLocaleString(localeFor(lang)) })
    : result.message ?? t('alert.done');
  return <p role="status" className="text-[11px] text-slate-700">
    {text}{' '}
    {result.status === 'queued_for_approval' && <Link to="/inbox" className="text-blue-700 underline">{t('alert.openApprovals')}</Link>}
    {result.status === 'open_approval' && <Link to="/inbox" className="text-blue-700 underline">{t('alert.reviewDraft')}</Link>}
  </p>;
}
