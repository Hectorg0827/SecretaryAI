import { useCallback, useEffect, useRef, useState } from 'react';
import {
  billBackRequests as requests, errorText, money, PROOF, type BillBackRequest, type DocumentKind, type RequestGroup, type RequestLine, type RequestReview,
  type RequestsData, type RequestSettings,
} from '../../lib/billBacks';
import { btn, btnLight, Field, input, Notice, Panel, Tag } from '../pricing/ui';

const KINDS: Record<DocumentKind, string> = { request: 'The bill back itself', ...PROOF, other: 'Other' };
const MARK = { matched: { tone: 'green', text: 'Found' }, assumed: { tone: 'amber', text: 'Please check' }, unclear: { tone: 'red', text: 'Pick one' } } as const;
const amountOk = (v: string) => /^\d+(\.\d{1,2})?$/.test(v.trim()) && Number(v) > 0;
const when = (iso: string) => new Date(iso).toLocaleString([], { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });

function Line({ line: l, suppliers, busy, locked, review }: { line: RequestLine; suppliers: string[]; busy: boolean; locked: boolean; review: (body: RequestReview) => void }) {
  const [amount, setAmount] = useState(l.amount ?? '');
  useEffect(() => { setAmount(l.amount ?? ''); }, [l.amount]);
  const answer = (pick: NonNullable<RequestReview['lines']>[string]) => review({ lines: { [l.n]: pick } });
  const save = () => { if (amountOk(amount) && Number(amount) !== Number(l.amount ?? 0)) answer({ amount: amount.trim() }); };
  const others = l.candidates.length > 0 ? l.candidates : suppliers;
  return (
    <li className="flex flex-wrap items-start gap-3 border-t border-slate-100 py-2 text-sm text-slate-800">
      <div className="min-w-0 flex-1 basis-64">
        <div className="flex flex-wrap items-center gap-2"><Tag tone={MARK[l.status].tone}>{MARK[l.status].text}</Tag><span>{l.product}</span></div>
        <p className="mt-1 text-xs text-slate-600">{[l.text !== l.product && `They wrote “${l.text}”`, l.account, l.cases && `${l.cases} cases`, l.invoice && `invoice ${l.invoice}`, l.date].filter(Boolean).join(' · ')}</p>
        {l.issues.map((x) => <p key={x} className="mt-1 text-xs text-amber-800">{x}</p>)}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {l.supplier && <span className="font-medium">{l.supplier}</span>}
        {!locked && l.status === 'assumed' && <button type="button" className={btnLight} disabled={busy} onClick={() => answer({ ok: true })}>Yes</button>}
        {!locked && l.status !== 'matched' && others.length > 0 && (
          <select aria-label={`Supplier for ${l.text}`} className={`${input} max-w-full`} disabled={busy} value="" onChange={(e) => e.target.value && answer({ supplier: e.target.value })}>
            <option value="">{l.supplier ? 'Another supplier…' : 'Pick the supplier…'}</option>{others.map((s) => <option key={s}>{s}</option>)}
          </select>
        )}
        <span className="flex items-center gap-1">$<input aria-label={`Amount for ${l.text}`} inputMode="decimal" className={`${input} w-24 text-right`} disabled={busy || locked} value={amount}
          onChange={(e) => setAmount(e.target.value)} onBlur={save} onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); save(); } }} /></span>
        {!locked && <button type="button" aria-label={`Remove ${l.text}`} className="text-xs text-slate-600 underline" disabled={busy} onClick={() => answer({ remove: true })}>Remove</button>}
      </div>
    </li>
  );
}

function Supplier({ request, group: g, sending, busy, run, review, onDone }: {
  request: BillBackRequest; group: RequestGroup; sending: boolean; busy: boolean; run: (p: Promise<unknown>, m?: string) => void; review: (body: RequestReview) => void;
  onDone: (error: string | null, message: string | null) => void;
}) {
  const [to, setTo] = useState(g.send_to);
  const [ask, setAsk] = useState(request.sender_email);
  const made = request.claims.find((c) => c.supplier.toLowerCase() === g.supplier.toLowerCase());
  const approve = () => run(requests.approve(request.id, g.supplier, g.amount, sending ? to.trim() : null).then((r) => {
    if (r.sent) onDone(null, `${r.claim_number}: QuickBooks invoice ${r.invoice} for ${money(g.amount)} was sent to ${r.to}.`);
    else if (r.note) onDone(`${r.claim_number} was not sent. ${r.note} Open it under Bill backs.`, null);
    else onDone(null, `${r.claim_number} is ready under Bill backs.`);
  }));
  return (
    <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-sm text-slate-800">
      <div className="flex flex-wrap items-center gap-2"><b>{g.supplier}</b><span className="tabular-nums">{money(g.amount)}</span>
        {made ? <Tag tone="green">{made.claim_number}</Tag> : <Tag tone={g.ready ? 'green' : 'amber'}>{g.ready ? 'Ready' : 'To finish'}</Tag>}</div>
      {!made && g.questions.map((q) => (
        <div key={q} className="mt-2 flex flex-wrap items-center gap-2"><span className="text-amber-800">{q}</span>
          {!g.method && q.startsWith('Does it pay') && (['credit', 'check'] as const).map((m) => <button key={m} type="button" className={btnLight} disabled={busy} onClick={() => review({ method: m, method_for: g.supplier })}>{m === 'credit' ? 'Credit' : 'Check'}</button>)}</div>
      ))}
      {!made && g.missing.length > 0 && (
        <div className="mt-2 space-y-2">
          <p className="text-amber-800">Still missing: {g.missing.join(', ')}.{request.status === 'waiting' && request.documents_asked_at && ` Asked on ${when(request.documents_asked_at)}.`}</p>
          <div className="flex flex-wrap items-end gap-2">
            <Field label="Ask this person"><input type="email" className={`${input} w-60`} value={ask} onChange={(e) => setAsk(e.target.value)} /></Field>
            <button type="button" className={btnLight} disabled={busy || !ask.includes('@')} onClick={() => run(requests.ask(request.id, g.supplier, ask.trim()), 'The email is in Pending Approvals. Approve it there to send it.')}>Write the email</button>
            <button type="button" className={btnLight} disabled={busy} onClick={() => review({ documents_ok: g.supplier })}>Send without them</button>
          </div>
        </div>
      )}
      {!made && (
        <div className="mt-2 flex flex-wrap items-end gap-2">
          {sending && <Field label="Supplier email"><input type="email" className={`${input} w-64`} value={to} onChange={(e) => setTo(e.target.value)} /></Field>}
          <button type="button" className={btn} disabled={busy || !g.ready || (sending && !to.includes('@'))} onClick={approve}>{sending ? `Approve and send ${money(g.amount)}` : 'Approve'}</button>
        </div>
      )}
    </div>
  );
}

function Request({ request: r, sending, suppliers, reload, onDone }: {
  request: BillBackRequest; sending: boolean; suppliers: string[]; reload: () => void; onDone: (error: string | null, message: string | null) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [kind, setKind] = useState<DocumentKind>('photos');
  const [add, setAdd] = useState({ product: '', amount: '', cases: '', account: '' });
  const file = useRef<HTMLInputElement>(null);
  const run = (p: Promise<unknown>, message?: string) => {
    setBusy(true); onDone(null, null);
    p.then(() => { if (message) onDone(null, message); reload(); }).catch((e) => { onDone(errorText(e), null); reload(); }).finally(() => setBusy(false));
  };
  const review = (body: RequestReview) => run(requests.review(r.id, body));
  const open = (id: string, name: string) => requests.openFile(r.id, id).then((blob) => {
    const url = URL.createObjectURL(blob); const link = document.createElement('a'); link.href = url; link.download = name; link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
  }).catch((e) => onDone(errorText(e), null));
  const x = r.result;
  const locked = r.claims.length > 0;
  return (
    <Panel title={x?.program || r.subject || 'Bill back'} actions={<Tag tone={r.status === 'waiting' ? 'slate' : 'amber'}>{r.status === 'waiting' ? 'Waiting for documents' : 'To review'}</Tag>}>
      <div className="space-y-3">
        <p className="text-xs text-slate-600">{r.code} · {r.source === 'typed' ? 'Typed in' : `${r.sender_name || r.sender_email} <${r.sender_email}>`} · {when(r.created_at)}</p>
        {!x && <p className="text-sm text-slate-600">Not matched yet. Press Gather now, or open it again in a few minutes.</p>}
        {x && (<>
          <div className="flex flex-wrap gap-3">
            <Field label="From"><input type="date" className={input} disabled={busy || locked} value={x.start} onChange={(e) => e.target.value && review({ start: e.target.value })} /></Field>
            <Field label="To"><input type="date" className={input} disabled={busy || locked} value={x.end} onChange={(e) => e.target.value && review({ end: e.target.value })} /></Field>
          </div>
          <ul>{x.lines.filter((l) => !l.removed).map((l) => <Line key={l.n} line={l} suppliers={suppliers} busy={busy} locked={locked} review={review} />)}</ul>
          {!locked && (
            <div className="flex flex-wrap items-end gap-2">
              <Field label="Add a line"><input className={`${input} w-48`} placeholder="la fuerza 750" value={add.product} onChange={(e) => setAdd({ ...add, product: e.target.value })} /></Field>
              <Field label="Account"><input className={`${input} w-36`} value={add.account} onChange={(e) => setAdd({ ...add, account: e.target.value })} /></Field>
              <Field label="Amount ($)"><input inputMode="decimal" className={`${input} w-24`} value={add.amount} onChange={(e) => setAdd({ ...add, amount: e.target.value })} /></Field>
              <button type="button" className={btnLight} disabled={busy || !add.product.trim() || !amountOk(add.amount)} onClick={() => { review({ add }); setAdd({ product: '', amount: '', cases: '', account: '' }); }}>Add</button>
            </div>
          )}
          {x.problems.filter((p) => !x.lines.some((l) => !l.removed && l.issues.some((i) => p.endsWith(i)))).map((p) => (
            <p key={p} className="flex flex-wrap items-center gap-2 text-sm text-amber-800">{p}.
              {p.startsWith('The request says') && <button type="button" className={btnLight} disabled={busy} onClick={() => review({ total_ok: true })}>Use {money(x.total)}</button>}
              {p.startsWith('Not everything') && <button type="button" className={btnLight} disabled={busy} onClick={() => review({ complete_ok: true })}>I checked, nothing is missing</button>}
              {p.startsWith('Possible repeat') && <button type="button" className={btnLight} disabled={busy} onClick={() => review({ not_repeat: true })}>It is a new one</button>}
            </p>
          ))}
        </>)}
        {r.warnings.map((w) => <p key={w} className="text-xs text-amber-800">{w}</p>)}
        <div className="space-y-2">
          <h3 className="text-sm font-semibold text-slate-900">Documents</h3>
          {r.documents.length === 0 && <p className="text-sm text-slate-600">None yet.</p>}
          {r.documents.map((d) => (
            <div key={d.id} className="flex flex-wrap items-center gap-2 text-sm">
              <button type="button" className="break-all text-left text-blue-700 underline" onClick={() => open(d.id, d.file_name)}>{d.file_name}</button>
              <select aria-label={`What ${d.file_name} is`} className={input} disabled={busy} value={d.kind} onChange={(e) => run(requests.setKind(r.id, d.id, e.target.value as DocumentKind))}>
                {Object.entries(KINDS).map(([k, label]) => <option key={k} value={k}>{label}</option>)}</select>
              {x && x.groups.length > 1 && (
                <select aria-label={`Who gets ${d.file_name}`} className={input} disabled={busy} value={d.goes_to ?? ''} onChange={(e) => run(requests.setGoesTo(r.id, d.id, e.target.value))}>
                  <option value="">Send to nobody</option>{x.groups.map((g) => <option key={g.supplier} value={g.supplier.toLowerCase()}>Send to {g.supplier}</option>)}<option value="*">Send to all of them</option></select>
              )}
            </div>
          ))}
          {x && x.groups.length > 1 && r.documents.length > 0 && <p className="text-xs text-slate-600">This request has more than one supplier. A file can show another supplier’s amounts, so choose who gets each one.</p>}
          <div className="flex flex-wrap items-center gap-2">
            <select aria-label="What the new document is" className={input} value={kind} onChange={(e) => setKind(e.target.value as DocumentKind)}>{Object.entries(KINDS).map(([k, label]) => <option key={k} value={k}>{label}</option>)}</select>
            <input ref={file} type="file" className="hidden" aria-label="Choose a document" accept=".pdf,.jpg,.jpeg,.png,.gif,.xlsx,.docx,.csv,.txt"
              onChange={(e) => { const chosen = e.target.files?.[0]; e.target.value = ''; if (chosen) run(requests.addFile(r.id, chosen, kind)); }} />
            <button type="button" className={btnLight} disabled={busy} onClick={() => file.current?.click()}>Add a document</button>
          </div>
        </div>
        {x?.groups.map((g) => <Supplier key={`${g.supplier}-${g.send_to}`} request={r} group={g} sending={sending} busy={busy} run={run} review={review} onDone={onDone} />)}
        <div className="flex flex-wrap items-center gap-4">
          {r.raw_excerpt && <details className="text-xs text-slate-600"><summary className="cursor-pointer">Original message</summary><pre className="mt-1 whitespace-pre-wrap font-sans">{r.raw_excerpt}</pre></details>}
          {!locked && <button type="button" className="ml-auto text-xs text-slate-600 underline" disabled={busy} onClick={() => run(requests.cancel(r.id), 'Removed.')}>This is not a bill back</button>}
        </div>
      </div>
    </Panel>
  );
}

function Settings({ data, onSaved, onError }: { data: RequestsData; onSaved: () => void; onError: (m: string) => void }) {
  const [f, setF] = useState<RequestSettings>(data.settings);
  const [accounts, setAccounts] = useState<{ id: string; name: string }[] | null>(null);
  const edit = data.can_edit_settings;
  const times = data.gathering.collect_times.join(' and ');
  return (
    <Panel title="Settings">
      <div className="space-y-3 text-sm text-slate-800">
        <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" disabled={!edit} checked={f.read_email} onChange={(e) => setF({ ...f, read_email: e.target.checked })} />
          <span>Find bill backs in the email<span className="block text-xs text-slate-600">Read together with the orders. {data.gathering.collect_on ? `Every day at ${times}.` : 'Automatic gathering is off: turn it on in Sales, Order Entry, or press Gather now.'}</span></span></label>
        <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" disabled={!edit} checked={f.send_on} onChange={(e) => setF({ ...f, send_on: e.target.checked })} />
          <span>Send through QuickBooks after I approve<span className="block text-xs text-slate-600">Makes the invoice to the supplier, adds the documents and emails it.</span></span></label>
        <div className="flex flex-wrap items-end gap-2">
          <Field label="QuickBooks income account for bill backs" hint="Ask your accountant which one to use">
            <select className={`${input} max-w-full`} disabled={!edit} value={f.qb_account_id ?? ''} onFocus={() => { if (!accounts && edit) requests.accounts().then((r) => setAccounts(r.accounts)).catch((e) => onError(errorText(e))); }}
              onChange={(e) => setF({ ...f, qb_account_id: e.target.value })}>
              <option value="">Choose…</option>
              {!accounts && f.qb_account_id && <option value={f.qb_account_id}>{data.settings.qb_account_name}</option>}
              {accounts?.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
            </select></Field>
        </div>
        {f.send_on && data.settings.send_on && !data.sending.on && <p className="text-xs text-amber-800">{data.sending.why}.</p>}
        {edit ? <button type="button" className={btn} onClick={() => requests.saveSettings(f).then(onSaved).catch((e) => onError(errorText(e)))}>Save settings</button> : <p className="text-xs text-slate-600">A manager or the owner can change these.</p>}
      </div>
    </Panel>
  );
}

export function RequestsTab() {
  const [data, setData] = useState<RequestsData | null>(null);
  const [suppliers, setSuppliers] = useState<string[]>([]);
  const [text, setText] = useState('');
  const [ref, setRef] = useState(() => crypto.randomUUID());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const load = useCallback(() => { requests.list().then(setData).catch((e) => setError(errorText(e))); }, []);
  useEffect(() => { load(); requests.suppliers().then((r) => setSuppliers(r.suppliers)).catch(() => setSuppliers([])); }, [load]);
  const done = (e: string | null, m: string | null) => { setError(e); setMessage(m); };
  const add = () => {
    setBusy(true); done(null, null);
    requests.type(text, ref).then(() => { setText(''); setRef(crypto.randomUUID()); load(); }).catch((e) => setError(errorText(e))).finally(() => setBusy(false));
  };
  const gather = () => { done(null, null); requests.gather().then(() => { setMessage('Reading your email. New bill backs show here in about a minute.'); window.setTimeout(load, 45_000); window.setTimeout(load, 90_000); }).catch((e) => setError(errorText(e))); };
  if (!data) return error ? <Notice error={error} /> : <p role="status" className="text-sm text-slate-500">Loading…</p>;
  return (
    <div className="space-y-4">
      <Notice error={error} message={message} />
      <div className="flex flex-wrap items-center gap-2"><p className="text-sm text-slate-700">{data.requests.length === 0 ? 'No bill backs are waiting.' : `${data.requests.length} waiting.`}</p>
        <button type="button" className={`${btnLight} ml-auto`} onClick={gather}>Gather now</button><button type="button" className={btnLight} onClick={load}>Refresh</button></div>
      {data.requests.map((r) => <Request key={r.id} request={r} sending={data.sending.on} suppliers={suppliers} reload={load} onDone={done} />)}
      <Panel title="Type or paste a bill back">
        <label className="block text-sm text-slate-800">What to charge, for which product, where and when
          <textarea rows={3} className={`${input} mt-1 w-full`} value={text} placeholder="Tasting at Dyckman Express on 12/12/2026, La Fuerza 750, $150" onChange={(e) => setText(e.target.value)} /></label>
        <button type="button" className={`${btn} mt-2`} disabled={busy || text.trim().length < 3} onClick={add}>{busy ? 'Reading…' : 'Read it'}</button>
      </Panel>
      <Settings key={JSON.stringify(data.settings)} data={data} onSaved={() => { setMessage('Saved.'); load(); }} onError={setError} />
    </div>
  );
}
