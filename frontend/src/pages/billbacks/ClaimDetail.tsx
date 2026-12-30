import { useCallback, useEffect, useState } from 'react';
import { billBacks, errorText, money, PROOF, proofCsv, today, type FullClaim, type Match, type Method } from '../../lib/billBacks';
import { downloadText } from '../insights/brandPortfolio';
import { btn, btnLight, cell, Field, Grid, input, Notice, row, Tag } from '../pricing/ui';

const OPEN = ['sent', 'approved', 'disputed', 'part_paid'];
const amountOk = (v: string) => /^\d+(\.\d{1,2})?$/.test(v) && Number(v) > 0;

function Payment({ claim, onDone, onError }: { claim: FullClaim; onDone: (m: string) => void; onError: (m: string) => void }) {
  const [matches, setMatches] = useState<Match[] | null>(null);
  const [f, setF] = useState({ method: claim.settlement_method as Method, amount: claim.remaining, reference: '', received_on: today(), final: false, quickbooks_id: undefined as string | undefined });
  const [note, setNote] = useState<string | null>(null);
  useEffect(() => { billBacks.payments(claim.id).then((r) => setMatches(r.matches)).catch((e) => { setMatches([]); setNote(errorText(e)); }); }, [claim.id]);
  const less = amountOk(f.amount) && Number(f.amount) < Number(claim.remaining);
  const use = (m: Match) => setF({ ...f, method: m.kind, reference: m.reference.slice(0, 120), received_on: m.date ?? f.received_on, quickbooks_id: m.id, amount: Number(m.amount) < Number(claim.remaining) ? m.amount : claim.remaining });
  return (
    <div className="space-y-2">
      <h4 className="text-sm font-semibold text-slate-900">Record the payment</h4>
      {note && <p className="text-xs text-amber-400">{note}</p>}
      {matches?.map((m) => (
        <div key={`${m.kind}-${m.id}`} className="flex flex-wrap items-center gap-2 text-sm text-slate-700">
          <span>QuickBooks {m.kind} {m.reference} · {money(m.amount)} · {m.date ?? 'no date'}. {m.why}.</span><button type="button" className={btnLight} onClick={() => use(m)}>Use this {m.kind}</button>
        </div>
      ))}
      <div className="flex flex-wrap items-end gap-2">
        <Field label="Received as"><select className={input} value={f.method} onChange={(e) => setF({ ...f, method: e.target.value as Method, quickbooks_id: undefined })}><option value="credit">Credit</option><option value="check">Check</option></select></Field>
        <Field label="Amount ($)"><input className={`${input} w-28`} inputMode="decimal" value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} /></Field>
        <Field label={f.method === 'check' ? 'Check number' : 'Credit number'}><input className={input} maxLength={120} value={f.reference} onChange={(e) => setF({ ...f, reference: e.target.value, quickbooks_id: undefined })} /></Field>
        <Field label="Received on"><input type="date" className={input} max={today()} value={f.received_on} onChange={(e) => setF({ ...f, received_on: e.target.value })} /></Field>
        <button type="button" className={btn} disabled={!amountOk(f.amount) || !f.reference.trim() || !f.received_on}
          onClick={() => billBacks.pay(claim.id, { ...f, final: less && f.final }).then((r) => onDone(r.status === 'paid' ? 'Paid in full.' : 'Payment recorded.')).catch((e) => onError(errorText(e)))}>Record</button>
      </div>
      {less && <label className="flex items-center gap-2 text-sm text-slate-700"><input type="checkbox" checked={f.final} onChange={(e) => setF({ ...f, final: e.target.checked })} /> This is all the supplier will pay</label>}
    </div>
  );
}

export function ClaimDetail({ id, canEdit, canSettle, onChanged }: { id: string; canEdit: boolean; canSettle: boolean; onChanged: (m: string) => void }) {
  const [claim, setClaim] = useState<FullClaim | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [sentOn, setSentOn] = useState(today());
  const [reply, setReply] = useState({ amount: '', note: '' });
  const [reason, setReason] = useState<string | null>(null);
  const [to, setTo] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => { billBacks.read(id).then(setClaim).catch((e) => setError(errorText(e))); }, [id]);
  useEffect(() => { load(); }, [load]);
  const act = (call: Promise<unknown>, m: string) => { setError(null); call.then(() => { onChanged(m); load(); }).catch((e) => setError(errorText(e))); };
  if (!claim) return error ? <Notice error={error} /> : <p role="status" className="text-sm text-slate-500">Loading…</p>;
  const sendTo = to ?? claim.qb_sent_to ?? claim.contact_email ?? '';
  const send = () => {
    setBusy(true); setError(null);
    billBacks.send(id, claim.claimed_amount, sendTo.trim())
      .then((r) => { if (r.sent) onChanged(`${r.claim_number}: QuickBooks invoice ${r.invoice} was sent to ${r.to}.`); else setError(r.note); load(); })
      .catch((e) => setError(errorText(e))).finally(() => setBusy(false));
  };
  const mail = `mailto:${encodeURIComponent(claim.contact_email ?? '')}?subject=${encodeURIComponent(`Bill back ${claim.claim_number}: ${claim.title}`)}&body=${encodeURIComponent(claim.letter)}`;
  return (
    <div className="space-y-4">
      <Notice error={error} />
      <p className="text-sm text-slate-700">{claim.cases} cases, {claim.period_start} to {claim.period_end}. The supplier pays {claim.terms}, by {claim.settlement_method}. {claim.approved_amount && `Approved ${money(claim.approved_amount)}. `}{claim.status_note}</p>
      {claim.payments.length > 0 && <ul className="text-sm text-slate-700">{claim.payments.map((p) => <li key={`${p.method}-${p.reference}`}>{p.received_on}: {p.method} {p.reference}, {money(p.amount)}</li>)}</ul>}
      <details open={claim.status === 'draft'}><summary className="cursor-pointer text-sm font-medium text-slate-900">Letter for the supplier</summary>
        <pre className="mt-2 whitespace-pre-wrap rounded-lg border border-slate-200 bg-white p-3 font-sans text-sm text-slate-800">{claim.letter}</pre>
        {claim.proof_required.some((p) => p === 'photos' || p === 'signed_form') && <p className="mt-1 text-xs text-amber-400">Attach these yourself: {claim.proof_required.filter((p) => p === 'photos' || p === 'signed_form').map((p) => PROOF[p].toLowerCase()).join(', ')}.</p>}
        <div className="mt-2 flex flex-wrap gap-2">
          <button type="button" className={btnLight} onClick={() => navigator.clipboard.writeText(claim.letter).then(() => setCopied(true)).catch(() => setError('Copy did not work here. Select the text and copy it.'))}>{copied ? 'Copied' : 'Copy letter'}</button>
          <button type="button" className={btnLight} onClick={() => downloadText(`${claim.claim_number}-proof.csv`, `\ufeff${proofCsv(claim)}`, 'text/csv')}>Download the proof list</button>
          <a className={btnLight} href={mail}>Open in my email</a>
        </div>
      </details>
      <details><summary className="cursor-pointer text-sm font-medium text-slate-900">Invoices behind it ({claim.evidence.length})</summary>
        <Grid head={['Invoice', 'Date', 'Account', 'Product', 'Cases', claim.evidence[0]?.amount ? 'Amount' : 'Sales']}>{claim.evidence.slice(0, 200).map((l, i) => <tr key={`${l.invoice}-${l.product}-${i}`} className={row}><td className={cell}>{l.invoice}</td><td className={cell}>{l.date}</td><td className={cell}>{l.account}</td><td className={cell}>{l.product}</td><td className={cell}>{Number(l.cases)}</td><td className={cell}>{money(l.amount ?? l.net_sales)}</td></tr>)}</Grid>
        {claim.evidence.length > 200 && <p className="text-xs text-slate-500">Showing 200. The proof list has all of them.</p>}
        {!claim.evidence[0]?.amount && <p className="mt-1 text-xs text-slate-500">Cases are the QuickBooks quantities. Returns on an invoice are subtracted; separate credit memos are not, so check those before sending.</p>}
      </details>
      {claim.qb_invoice_number && <p className="text-sm text-slate-700">QuickBooks invoice {claim.qb_invoice_number}{claim.qb_state === 'sent' && ` was sent to ${claim.qb_sent_to}`}.</p>}
      {claim.qb_note && <p role="alert" className="text-sm text-red-700">{claim.qb_note}</p>}
      {canEdit && claim.can_send && claim.status === 'draft' && (
        <div className="flex flex-wrap items-end gap-2">
          <Field label="Supplier email"><input type="email" className={`${input} w-64`} value={sendTo} onChange={(e) => setTo(e.target.value)} /></Field>
          <button type="button" className={btn} disabled={busy || !sendTo.includes('@')} onClick={send}>{busy ? 'Sending…' : `Approve and send ${money(claim.claimed_amount)}`}</button>
          <p className="basis-full text-xs text-slate-600">This makes the invoice in QuickBooks, adds the documents and emails it to the supplier.</p>
        </div>
      )}
      {canEdit && OPEN.includes(claim.status) && (
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" className={btnLight} onClick={() => act(billBacks.remind(id), 'The follow-up is in Pending Approvals. Approve it there to send it.')}>Write a follow-up email</button>
          {Boolean(claim.reminders) && <span className="text-xs text-slate-600">{claim.reminders} written so far</span>}
        </div>
      )}
      {canEdit && claim.status === 'draft' && !claim.can_send && <div className="flex flex-wrap items-end gap-2"><Field label="I sent it on"><input type="date" className={input} max={today()} value={sentOn} onChange={(e) => setSentOn(e.target.value)} /></Field>
        <button type="button" className={btn} disabled={!sentOn} onClick={() => act(billBacks.sent(id, sentOn), `${claim.claim_number}: marked as sent. Lola will follow the payment.`)}>Mark as sent</button></div>}
      {canEdit && ['sent', 'approved', 'disputed'].includes(claim.status) && (
        <div className="space-y-2"><h4 className="text-sm font-semibold text-slate-900">What did the supplier answer?</h4>
          <div className="flex flex-wrap items-end gap-2">
            <Field label="Approved amount ($)" hint="Blank means all of it"><input className={`${input} w-32`} inputMode="decimal" value={reply.amount} onChange={(e) => setReply({ ...reply, amount: e.target.value })} /></Field>
            <Field label="Note" hint="Needed if it is disputed"><input className={input} maxLength={1000} value={reply.note} onChange={(e) => setReply({ ...reply, note: e.target.value })} /></Field>
            <button type="button" className={btnLight} disabled={reply.amount !== '' && !amountOk(reply.amount)} onClick={() => act(billBacks.reply(id, 'approved', reply.amount, reply.note), 'Approval recorded.')}>Approved</button>
            <button type="button" className={btnLight} disabled={reply.note.trim().length < 3} onClick={() => act(billBacks.reply(id, 'disputed', '', reply.note), 'Dispute recorded.')}>Disputed</button>
          </div></div>
      )}
      {canSettle && OPEN.includes(claim.status) && <Payment key={claim.received_amount} claim={claim} onDone={(m) => { setError(null); onChanged(`${claim.claim_number}: ${m}`); load(); }} onError={setError} />}
      {canEdit && ['draft', 'sent', 'approved', 'disputed', 'part_paid'].includes(claim.status) && (
        <div className="flex flex-wrap items-end gap-2">
          {reason === null ? <button type="button" className="text-xs text-slate-600 underline" onClick={() => setReason('')}>{claim.status === 'part_paid' ? 'Close it without the rest' : 'Cancel this bill back'}</button> : (
            <><Field label="Why?"><input className={input} value={reason} onChange={(e) => setReason(e.target.value)} /></Field>
              <button type="button" className={btnLight} disabled={reason.trim().length < 3} onClick={() => act(claim.status === 'part_paid' ? billBacks.close(id, reason) : billBacks.cancel(id, reason), claim.status === 'part_paid' ? 'Closed.' : 'Cancelled.')}>{claim.status === 'part_paid' ? 'Close it' : 'Cancel it'}</button></>)}
        </div>
      )}
      {claim.status === 'short_paid' && <Tag tone="amber">{money(claim.remaining)} was not paid</Tag>}
    </div>
  );
}
