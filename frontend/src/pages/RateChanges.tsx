import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { Link } from 'react-router-dom';
import { errorText, pricingDesk, rateChanges, showRate, todayIso, type Rate, type RateChange, type Review, type Step } from '../lib/pricingDesk';
import { btn, btnLight, Field, input, Notice, Panel, Tag } from './pricing/ui';

const DEPARTMENT: Record<string, string> = { compliance: 'Compliance', pricing: 'Pricing', finance: 'Finance', leadership: 'Leadership' };
const STATUS: Record<RateChange['status'], { tone: 'amber' | 'green' | 'slate'; text: string }> = {
  needs_confirmation: { tone: 'amber', text: 'Needs confirmation' }, confirmed: { tone: 'amber', text: 'In progress' }, completed: { tone: 'green', text: 'Done by everyone' }, dismissed: { tone: 'slate', text: 'Dismissed' },
};

function StepRow({ step, change, onDone, onError }: { step: Step; change: string; onDone: (m: string) => void; onError: (m: string) => void }) {
  return (
    <li className="flex flex-wrap items-start gap-2 border-t border-slate-100 py-2 text-sm">
      <span className="w-24 shrink-0 font-semibold text-slate-900">{DEPARTMENT[step.department]}</span>
      <span className="min-w-0 flex-1 basis-60 text-slate-700">{step.instruction}</span>
      <Tag tone={step.status !== 'open' ? 'green' : step.overdue ? 'red' : 'slate'}>{step.status === 'done' ? 'Done' : step.status === 'not_needed' ? 'Not needed' : step.overdue ? `Late, was due ${step.due_on}` : `Due ${step.due_on}`}</Tag>
      {step.can_finish && <button type="button" className={btnLight} onClick={() => rateChanges.stepDone(change, step.department, step.step_key, '').then(() => onDone('Step finished.')).catch((e) => onError(errorText(e)))}>Mark done</button>}
    </li>
  );
}

function ChangeCard({ change, canConfirm, onDone, onError }: { change: RateChange; canConfirm: boolean; onDone: (m: string) => void; onError: (m: string) => void }) {
  const [checked, setChecked] = useState(false);
  const [date, setDate] = useState(change.effective_on);
  const [reason, setReason] = useState<string | null>(null);
  const { prices } = change;
  return (
    <article className="space-y-3 rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <div className="flex flex-wrap items-center gap-2"><h3 className="font-semibold text-slate-900">{change.title}</h3><Tag tone={STATUS[change.status].tone}>{STATUS[change.status].text}</Tag></div>
      <p className="text-sm text-slate-700">
        {showRate(change.old_value, change.value_unit)} → <strong>{showRate(change.new_value, change.value_unit)}</strong> from {change.effective_on}. {change.found_by === 'monthly_review' ? 'Found in the monthly review.' : 'Reported by your team.'}{' '}
        <a className="underline" href={change.source_url} target="_blank" rel="noreferrer">Official source</a>
      </p>
      {change.evidence && <p className="text-xs text-slate-600">{change.evidence}</p>}
      {change.status === 'needs_confirmation' && canConfirm && (
        <div className="space-y-2 rounded-lg border border-amber-500/50 bg-slate-50 p-3">
          <div className="flex flex-wrap items-end gap-3">
            <Field label="Starts on"><input type="date" className={input} value={date} onChange={(e) => setDate(e.target.value)} /></Field>
            <label className="flex items-center gap-2 pb-1.5 text-sm text-slate-800"><input type="checkbox" checked={checked} onChange={(e) => setChecked(e.target.checked)} /> I checked the official source</label>
            <button type="button" className={btn} disabled={!checked || !date} onClick={() => rateChanges.confirm(change.id, { effective_on: date }).then((r) => onDone(`Confirmed. ${r.proposed} new prices went to Pricing.`)).catch((e) => onError(errorText(e)))}>Confirm this rate</button>
            <button type="button" className={btnLight} onClick={() => setReason(reason === null ? '' : null)}>Dismiss</button>
          </div>
          {reason !== null && <div className="flex flex-wrap items-end gap-2"><Field label="Why is it not a real change?"><input className={input} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
            <button type="button" className={btnLight} disabled={reason.trim().length < 5} onClick={() => rateChanges.dismiss(change.id, reason).then(() => onDone('Dismissed.')).catch((e) => onError(errorText(e)))}>Dismiss it</button></div>}
        </div>
      )}
      <p className="text-sm text-slate-700">Prices: {prices.proposed} waiting, {prices.approved} approved, {prices.to_post} to post, {prices.posted} posted. <Link className="underline" to="/pricing">Open the Pricing Desk</Link></p>
      <ul>{change.steps.map((s) => <StepRow key={`${s.department}-${s.step_key}`} step={s} change={change.id} onDone={onDone} onError={onError} />)}</ul>
    </article>
  );
}

function Report({ onDone, onError }: { onDone: (m: string) => void; onError: (m: string) => void }) {
  const [rates, setRates] = useState<Rate[]>([]);
  const [f, setF] = useState({ rate_key: '', new_value: '', effective_on: todayIso(), source_url: '', note: '' });
  useEffect(() => { pricingDesk.rates().then((r) => setRates(r.rates)).catch((e) => onError(errorText(e))); }, [onError]);
  const rate = rates.find((r) => r.key === f.rate_key);
  const send = (e: FormEvent) => {
    e.preventDefault();
    rateChanges.report(f).then((r) => onDone(`Every department was told. ${r.proposed} new prices are ready.${r.products_incomplete.length ? ` ${r.products_incomplete.length} products could not be calculated yet.` : ''}`)).catch((err) => onError(errorText(err)));
  };
  return (
    <form onSubmit={send} className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
      <Field label="What changed?"><select required className={`${input} w-full`} value={f.rate_key} onChange={(e) => setF({ ...f, rate_key: e.target.value })}><option value="">Choose</option>{rates.map((r) => <option key={r.key} value={r.key}>{r.title}</option>)}</select></Field>
      <Field label="New rate" hint={rate ? `Now ${showRate(rate.confirmed_value ?? rate.suggested_value, rate.unit)}` : undefined}><input required className={`${input} w-full`} inputMode="decimal" pattern="[0-9]{1,6}(\.[0-9]{1,6})?" value={f.new_value} onChange={(e) => setF({ ...f, new_value: e.target.value })} /></Field>
      <Field label="Starts on"><input required type="date" className={`${input} w-full`} value={f.effective_on} onChange={(e) => setF({ ...f, effective_on: e.target.value })} /></Field>
      <Field label="Official link (.gov)"><input required type="url" className={`${input} w-full`} value={f.source_url} onChange={(e) => setF({ ...f, source_url: e.target.value })} /></Field>
      <div><button type="submit" className={btn}>Tell every department</button></div>
    </form>
  );
}

function ReviewCard({ review }: { review: Review }) {
  const { summary } = review;
  const look = review.results.filter((r) => r.result === 'check_by_hand').sort((a, b) => Number(b.urgent ?? false) - Number(a.urgent ?? false));
  return (
    <div className="space-y-3 text-sm text-slate-700">
      <p><strong>{new Date(`${review.review_month}T12:00:00`).toLocaleDateString(undefined, { month: 'long', year: 'numeric' })}:</strong> {summary.checked} rates checked. {summary.same} are the same, {summary.changed} changed, {summary.check_by_hand} need a person to look.</p>
      {look.length > 0 && (
        <details open={look.some((r) => r.urgent)}><summary className="cursor-pointer font-medium text-slate-900">Please check these by hand ({look.length})</summary>
          <ul className="mt-2 space-y-1">{look.map((r, i) => <li key={`${r.title}-${i}`} className={r.urgent ? 'text-red-400' : ''}>{r.title}: {showRate(r.value, r.unit)}. Lola could not confirm it: {r.why}. <a className="underline" href={r.source_url} target="_blank" rel="noreferrer">Open</a></li>)}</ul></details>
      )}
      {summary.notices.length > 0 && (
        <details><summary className="cursor-pointer font-medium text-slate-900">New official notices to read ({summary.notices.length})</summary>
          <ul className="mt-2 space-y-1">{summary.notices.map((n) => <li key={n.url}>{n.date} · {n.topic}: <a className="underline" href={n.url} target="_blank" rel="noreferrer">{n.title}</a></li>)}</ul></details>
      )}
      {!summary.notices_complete && <p className="text-amber-400">The list of new notices may be incomplete: the Federal Register could not be read fully.</p>}
    </div>
  );
}

export function RateChanges() {
  const [data, setData] = useState<{ changes: RateChange[]; can_confirm: boolean; can_report: boolean } | null>(null);
  const [reviews, setReviews] = useState<{ reviews: Review[]; can_run: boolean } | null>(null);
  const [reporting, setReporting] = useState(false);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const load = useCallback(() => {
    Promise.all([rateChanges.list(), rateChanges.reviews()]).then(([c, r]) => { setData(c); setReviews(r); }).catch((e) => setError(errorText(e)));
  }, []);
  useEffect(() => { load(); }, [load]);
  const done = useCallback((m: string) => { setMessage(m); setError(null); setReporting(false); load(); }, [load]);
  const fail = useCallback((m: string) => { setError(m); setMessage(null); }, []);
  const run = () => {
    setRunning(true); setError(null);
    rateChanges.runReview().then((s) => done(`Review finished: ${s.changed} changed, ${s.check_by_hand} to check by hand.`)).catch((e) => fail(errorText(e))).finally(() => setRunning(false));
  };
  return (
    <div className="h-full overflow-auto bg-slate-50">
      <div className="mx-auto max-w-5xl space-y-4 p-4 sm:p-6">
        <div>
          <h1 className="text-xl font-bold text-slate-900">Rate Changes</h1>
          <p className="text-sm text-slate-600">On the 1st of every month Lola checks the laws, taxes, tariffs and fees in your prices. Each change is followed until every department has done its part.</p>
        </div>
        <Notice error={error} message={message} />
        <Panel title="Monthly review" actions={reviews?.can_run && <button type="button" className={btnLight} disabled={running} onClick={run}>{running ? 'Checking the official pages…' : 'Check now'}</button>}>
          {reviews && reviews.reviews.length === 0 && <p className="text-sm text-slate-600">No review yet. The first one runs on the 1st, or press Check now.</p>}
          {reviews?.reviews[0] && <ReviewCard review={reviews.reviews[0]} />}
        </Panel>
        {data?.can_report && (
          <Panel title="Heard about a change?" actions={<button type="button" className={btnLight} onClick={() => setReporting(!reporting)}>{reporting ? 'Close' : 'Report a change'}</button>}>
            {reporting ? <Report onDone={done} onError={fail} /> : <p className="text-sm text-slate-600">Report a new tax or tariff here. Lola works out the new prices and tells Compliance, Pricing, Finance and Leadership.</p>}
          </Panel>
        )}
        {!data && !error && <p role="status" className="text-sm text-slate-500">Loading…</p>}
        {data && data.changes.length === 0 && <p className="text-sm text-slate-600">No rate changes so far.</p>}
        {data?.changes.map((c) => <ChangeCard key={c.id} change={c} canConfirm={data.can_confirm} onDone={done} onError={fail} />)}
      </div>
    </div>
  );
}
