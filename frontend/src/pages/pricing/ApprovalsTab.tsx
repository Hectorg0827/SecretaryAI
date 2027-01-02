import { useCallback, useEffect, useState } from 'react';
import { api } from '../../lib/api';
import { errorText, pricingDesk, usd, type Proposal } from '../../lib/pricingDesk';
import { btn, btnLight, Field, input, Notice, Panel, Tag } from './ui';

const OPTION: Record<string, string> = { keep_margin: 'Keep the same margin', pass_through: 'Add only the extra cost', hold_price: 'Keep the price', target_margin: 'Your target margin' };

function Decide({ p, onDone, onError }: { p: Proposal; onDone: (m: string) => void; onError: (m: string) => void }) {
  const [price, setPrice] = useState(p.proposed_price);
  const [reason, setReason] = useState<string | null>(null);
  const act = (call: () => Promise<unknown>, text: string) => call().then(() => onDone(text)).catch((e) => onError(errorText(e)));
  const blocked = !p.rate_confirmed ? 'Waiting for an owner or manager to confirm the new rate.' : p.mine ? 'You proposed this price, so someone else has to approve it.' : null;
  return (
    <div className="space-y-2">
      {p.options && (
        <div className="flex flex-wrap gap-2">
          {Object.entries(p.options).filter(([k]) => k in OPTION).map(([k, o]) => typeof o === 'object' && (
            <button key={k} type="button" className={`${btnLight} ${price === o.price ? 'ring-2 ring-slate-900' : ''}`} onClick={() => setPrice(o.price)}>{OPTION[k]}: {usd(o.price)} ({o.margin_pct}%)</button>
          ))}
        </div>
      )}
      <div className="flex flex-wrap items-end gap-2">
        <Field label="Price per case ($)"><input className={`${input} w-28`} inputMode="decimal" value={price} onChange={(e) => setPrice(e.target.value)} /></Field>
        <button type="button" className={btn} disabled={blocked !== null || !/^\d+(\.\d{1,2})?$/.test(price)} onClick={() => act(() => pricingDesk.approve(p.id, price), `${p.name}: ${usd(price)} approved.`)}>Approve</button>
        <button type="button" className={btnLight} onClick={() => setReason(reason === null ? '' : null)}>Reject</button>
        {blocked && <span className="text-xs text-amber-400">{blocked}</span>}
      </div>
      {reason !== null && (
        <div className="flex flex-wrap items-end gap-2">
          <Field label="Why?"><input className={input} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
          <button type="button" className={btnLight} disabled={reason.trim().length < 3} onClick={() => act(() => pricingDesk.reject(p.id, reason), `${p.name}: rejected.`)}>Reject this price</button>
        </div>
      )}
    </div>
  );
}

function Posting({ p, onDone, onError }: { p: Proposal; onDone: (m: string) => void; onError: (m: string) => void }) {
  const [price, setPrice] = useState('');
  const [reference, setReference] = useState('');
  const send = () => pricingDesk.posted(p.id, price, reference).then((r) => (r.matches ? onDone(`${p.name}: posted price matches.`)
    : onError(`${p.name}: the posted price is different from the approved ${usd(p.approved_price)}. Correct it at the state and record it again.`))).catch((e) => onError(errorText(e)));
  return (
    <div className="flex flex-wrap items-end gap-2">
      <Field label="Price you posted ($)"><input className={`${input} w-28`} inputMode="decimal" value={price} onChange={(e) => setPrice(e.target.value)} /></Field>
      <Field label="Confirmation or reference"><input className={input} value={reference} onChange={(e) => setReference(e.target.value)} maxLength={300} /></Field>
      <button type="button" className={btn} disabled={!/^\d+(\.\d{1,2})?$/.test(price) || reference.trim().length < 2} onClick={send}>Record posting</button>
    </div>
  );
}

function Facts({ p }: { p: Proposal }) {
  return (
    <p className="text-sm text-slate-700">
      {p.market_code} · {p.package_label} · now {usd(p.current_price)}{p.new_cost && <> · cost {p.current_cost ? `${usd(p.current_cost)} to ` : ''}{usd(p.new_cost)}</>} · starts {p.effective_from}{p.posting_due_on && <> · post by {p.posting_due_on}</>}
    </p>
  );
}

export function ApprovalsTab() {
  const [data, setData] = useState<{ proposals: Proposal[]; can_approve: boolean; can_post: boolean } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const load = useCallback(() => { pricingDesk.proposals().then(setData).catch((e) => setError(errorText(e))); }, []);
  useEffect(() => { load(); }, [load]);
  const done = (m: string) => { setMessage(m); setError(null); load(); };
  const fail = (m: string) => { setError(m); setMessage(null); load(); };
  const waiting = data?.proposals.filter((p) => p.status === 'proposed') ?? [];
  const posting = data?.proposals.filter((p) => p.status === 'approved' && (p.posting_state === 'to_post' || p.posting_state === 'mismatch')) ?? [];
  const past = data?.proposals.filter((p) => !waiting.includes(p) && !posting.includes(p)).slice(0, 30) ?? [];
  const card = 'space-y-2 rounded-lg border border-slate-200 p-3';
  return (
    <div className="space-y-4">
      <Notice error={error} message={message} />
      <TradeReview />
      <Panel title={`Waiting for approval (${waiting.length})`}>
        {data && waiting.length === 0 && <p className="text-sm text-slate-600">Nothing is waiting.</p>}
        <div className="space-y-3">{waiting.map((p) => (
          <article key={p.id} className={card}>
            <h3 className="font-semibold text-slate-900">{p.name}</h3><Facts p={p} /><p className="text-xs text-slate-600">{p.reason}</p>
            {data?.can_approve && <Decide p={p} onDone={done} onError={fail} />}
          </article>
        ))}</div>
      </Panel>
      <Panel title={`To post with the state (${posting.length})`}>
        {data && posting.length === 0 && <p className="text-sm text-slate-600">Nothing to post.</p>}
        <div className="space-y-3">{posting.map((p) => (
          <article key={p.id} className={card}>
            <h3 className="font-semibold text-slate-900">{p.name}: {usd(p.approved_price)} {p.posting_state === 'mismatch' && <Tag tone="red">Posted at {usd(p.posted_price)}</Tag>}</h3><Facts p={p} />
            {data?.can_post && <Posting p={p} onDone={done} onError={fail} />}
          </article>
        ))}</div>
      </Panel>
      {past.length > 0 && (
        <Panel title="Decided">
          <ul className="space-y-1 text-sm text-slate-700">{past.map((p) => (
            <li key={p.id}>{p.name} ({p.market_code}): {p.status === 'approved' ? `${usd(p.approved_price)} from ${p.effective_from}` : `rejected, ${p.reason}`}{p.posting_state === 'posted' && ` · posted, ${p.posted_reference}`}</li>
          ))}</ul>
        </Panel>
      )}
    </div>
  );
}


function TradeReview() {
  const [state, setState] = useState('NY');
  const [category, setCategory] = useState('spirits');
  const [kind, setKind] = useState('discount');
  const [amount, setAmount] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState<{ overall: string; findings: { jurisdiction_code: string; explanation: string }[] } | null>(null);
  const check = async () => {
    setBusy(true); setResult(null); setError('');
    try { setResult(await api.post<{ overall: string; findings: { jurisdiction_code: string; explanation: string }[] }>('/api/pricing-desk/trade-review', {state: state.toUpperCase(), category, kind, value_usd: amount})); }
    catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  };
  return <Panel title="Trade practice review">
    <p className="text-sm text-slate-600">Evaluate a proposed gift, discount or promotion against recorded federal and state rules before execution. This does not approve or launch an offer.</p>
    <div className="mt-2 flex flex-wrap items-end gap-2">
      <Field label="State"><input className={input + ' w-20 uppercase'} value={state} maxLength={2} disabled={busy} onChange={e=>{setState(e.target.value);setResult(null);}} /></Field>
      <Field label="Category"><select className={input} value={category} disabled={busy} onChange={e=>{setCategory(e.target.value);setResult(null);}}>{['beer','wine','spirits','non_alcoholic','hemp_thc'].map(x=><option key={x} value={x}>{x.replace('_',' ')}</option>)}</select></Field>
      <Field label="Practice"><select className={input} value={kind} disabled={busy} onChange={e=>{setKind(e.target.value);setResult(null);}}>{['discount','promotion','gift'].map(x=><option key={x}>{x}</option>)}</select></Field>
      <Field label="Proposed value ($)"><input className={input + ' w-28'} inputMode="decimal" value={amount} disabled={busy} onChange={e=>{setAmount(e.target.value);setResult(null);}} /></Field>
      <button className={btnLight} type="button" disabled={busy||state.length!==2||!/^\d+(\.\d{1,2})?$/.test(amount)} onClick={()=>void check()}>{busy?'Checking…':'Check practice'}</button>
    </div>
    {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
    {result && <div role="status" className="mt-2 text-sm space-y-1"><strong className={result.overall==='within_verified_limits'?'text-emerald-700':'text-amber-700'}>{result.overall.replaceAll('_',' ')}</strong>{result.findings.map(f=><p key={f.jurisdiction_code}>{f.jurisdiction_code}: {f.explanation}</p>)}<p>Human review of the complete transaction is still required.</p></div>}
  </Panel>;
}
