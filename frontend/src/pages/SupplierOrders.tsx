import { useCallback, useEffect, useState } from 'react';
import { cash, errorText, supplierOrders as api, type OrderLine, type OrderReview, type OrderSettings, type SupplierOrder, type SupplierOrdersData } from '../lib/supplierOrders';
import { btn, btnLight, Field, input, Notice, Panel, Tag } from './pricing/ui';

const MARK = { matched: { tone: 'green', text: 'Found' }, assumed: { tone: 'amber', text: 'Please check' }, unclear: { tone: 'red', text: 'Pick one' } } as const;
const day = (iso: string) => new Date(`${iso}T12:00:00`).toLocaleDateString([], { month: 'short', day: 'numeric', year: 'numeric' });
const good = (v: string, places: number) => new RegExp(`^\\d+(\\.\\d{1,${places}})?$`).test(v.trim()) && Number(v) > 0;
type Done = (error: string | null, message: string | null) => void;

/** A number that saves when you leave the box or press Enter. */
function NumberBox({ label, value, places, width, busy, save }: { label: string; value: string; places: number; width: string; busy: boolean; save: (v: string) => void }) {
  const [text, setText] = useState(value);
  useEffect(() => { setText(value); }, [value]);
  const done = () => { if (good(text, places) && Number(text) !== Number(value || 0)) save(text.trim()); };
  return <input aria-label={label} inputMode="decimal" className={`${input} ${width} text-right`} disabled={busy} value={text} onChange={(e) => setText(e.target.value)} onBlur={done}
    onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); done(); } }} />;
}

function Line({ line: l, currency, busy, answer }: { line: OrderLine; currency: string; busy: boolean; answer: (pick: NonNullable<OrderReview['lines']>[string]) => void }) {
  const others = l.candidates.filter((c) => c.item_id !== l.item_id);
  const tone = l.issues.length === 0 ? MARK.matched : l.status === 'unclear' ? MARK.unclear : MARK.assumed;
  return (
    <li className="flex flex-wrap items-start gap-3 border-t border-slate-100 py-2 text-sm text-slate-800">
      <div className="min-w-0 flex-1 basis-64">
        <div className="flex flex-wrap items-center gap-2"><Tag tone={tone.tone}>{tone.text}</Tag><span className="font-medium">{l.item_name || 'Not found'}</span></div>
        <div className="text-xs text-slate-600">You wrote “{l.asked}”{l.sku && ` · ${l.sku}`}</div>
        {l.issues.map((i) => <div key={i} className="text-xs text-amber-800">{i}</div>)}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {l.can_confirm && <button type="button" className={btnLight} disabled={busy} onClick={() => answer({ ok: true })}>Yes, that is right</button>}
        {others.length > 0 && l.issues.length > 0 && (
          <select aria-label={`Product for ${l.asked}`} className={`${input} max-w-full`} disabled={busy} value="" onChange={(e) => e.target.value && answer({ item_id: e.target.value })}>
            <option value="">{l.item_id ? 'Another product…' : 'Pick the product…'}</option>{others.map((c) => <option key={c.item_id} value={c.item_id}>{c.name}</option>)}
          </select>)}
        <label className="flex items-center gap-1"><NumberBox label={`Cases of ${l.asked}`} value={l.qty} places={2} width="w-20" busy={busy} save={(qty) => answer({ qty })} /> cases</label>
        <label className="flex items-center gap-1">at {currency === 'USD' ? '$' : currency}<NumberBox label={`Cost of ${l.asked}`} value={l.cost ?? ''} places={4} width="w-24" busy={busy} save={(cost) => answer({ cost })} /></label>
        <span className="w-24 text-right tabular-nums">{cash(l.amount, currency)}</span>
        <button type="button" aria-label={`Remove ${l.asked}`} className="text-xs text-slate-600 underline" disabled={busy} onClick={() => answer({ remove: true })}>Remove</button>
      </div>
    </li>
  );
}

function Order({ order: o, sending, today, suppliers, reload, onDone }: {
  order: SupplierOrder; sending: SupplierOrdersData['sending']; today: string; suppliers: { id: string; name: string }[]; reload: () => void; onDone: Done;
}) {
  const x = o.result;
  const [busy, setBusy] = useState(false);
  const [to, setTo] = useState(o.sent_to ?? x?.supplier.email ?? '');
  const [add, setAdd] = useState('');
  const [note, setNote] = useState(x?.note ?? '');
  const [shipTo, setShipTo] = useState(x?.ship_to ?? '');
  const savedShipTo = x?.ship_to ?? '';
  useEffect(() => { setShipTo(savedShipTo); }, [savedShipTo]);
  const known = x?.supplier.email ?? '';
  useEffect(() => { if (o.status === 'review') setTo(known); }, [known, o.status]);
  const run = (p: Promise<unknown>, message?: string) => {
    setBusy(true); onDone(null, null);
    p.then(() => { if (message) onDone(null, message); }).catch((e) => onDone(errorText(e), null)).finally(() => { setBusy(false); reload(); });
  };
  const review = (body: OrderReview) => run(api.review(o.id, body));
  if (!x) return null;
  const s = x.supplier, total = o.total ?? x.total;
  const approve = () => run(api.approve(o.id, o.version, to.trim())
    .then((r) => onDone(null, `Purchase order ${r.number} for ${cash(total, s.currency)} is in QuickBooks and was sent to ${r.to}.`)));
  const cancel = () => run(api.cancel(o.id).then((r) => onDone(null, r.in_quickbooks ? `Stopped here. If ${r.number} is in QuickBooks, close it there too.` : 'Removed.')));

  if (o.status === 'sent') {
    const late = !!o.expected_by && o.expected_by < today;
    return (
      <Panel title={`${o.supplier} · ${o.number}`} actions={<Tag tone={late ? 'red' : 'slate'}>{late ? 'Proforma is late' : 'Waiting for the proforma'}</Tag>}>
        <p className="text-sm text-slate-800">{cash(total, s.currency)} · sent {o.sent_on && day(o.sent_on)} to {o.sent_to} · proforma expected by {o.expected_by && day(o.expected_by)}{o.reminders > 0 && ` · ${o.reminders} follow-up${o.reminders > 1 ? 's' : ''} written`}</p>
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <button type="button" className={btn} disabled={busy} onClick={() => run(api.received(o.id), `${o.number}: proforma received.`)}>Proforma received</button>
          <button type="button" className={btnLight} disabled={busy} onClick={() => run(api.followUp(o.id), 'The follow-up is in Pending Approvals. Approve it there to send it.')}>Write a follow-up</button>
          <button type="button" className="ml-auto text-xs text-slate-600 underline" disabled={busy} onClick={cancel}>Stop following up</button>
        </div>
      </Panel>
    );
  }
  const send = (label: string) => (
    <div className="flex flex-wrap items-end gap-2">
      <Field label="Supplier email"><input type="email" className={`${input} w-64`} value={to} onChange={(e) => setTo(e.target.value)} /></Field>
      <button type="button" className={btn} disabled={busy || !sending.on || (o.status === 'review' && !x.ready) || !to.includes('@')} onClick={approve}>{label}</button>
      {!sending.on && <span className="text-xs text-amber-800">{sending.why}.</span>}
    </div>
  );
  if (o.status !== 'review') {
    return (
      <Panel title={`${o.supplier} · ${o.number}`} actions={<Tag tone="amber">{o.status === 'failed' ? 'Not finished' : 'Sending…'}</Tag>}>
        <div className="space-y-3">{o.qb_note && <p className="text-sm text-amber-800">{o.qb_note}.</p>}{send(`Continue sending ${cash(total, s.currency)}`)}
          {o.status === 'failed' && <button type="button" className="text-xs text-slate-600 underline" disabled={busy} onClick={cancel}>Cancel this order</button>}</div>
      </Panel>
    );
  }
  const general = x.problems.filter((p) => p !== s.note && !x.lines.some((l) => !l.removed && l.issues.some((i) => p.endsWith(i))));
  return (
    <Panel title={s.name || 'New order'} actions={<Tag tone={x.ready ? 'green' : 'amber'}>{x.ready ? 'Ready' : 'To finish'}</Tag>}>
      <div className="space-y-3">
        {o.qb_note && <p className="text-sm text-amber-800">{o.qb_note}.</p>}
        <div className="flex flex-wrap items-center gap-2 text-sm text-slate-800">
          <Tag tone={MARK[s.status].tone}>{MARK[s.status].text}</Tag><span className="font-medium">{s.name || 'Supplier'}</span>
          {s.note && <span className={s.status === 'matched' ? 'text-xs text-slate-600' : 'text-xs text-amber-800'}>{s.note}</span>}
          {s.status === 'assumed' && <button type="button" className={btnLight} disabled={busy} onClick={() => review({ supplier_ok: true })}>Yes, that is right</button>}
          <select aria-label="Supplier" className={`${input} max-w-full`} disabled={busy} value="" onChange={(e) => e.target.value && review({ supplier_id: e.target.value })}>
            <option value="">{s.id ? 'Another supplier…' : 'Pick the supplier…'}</option>{(s.id || s.candidates.length === 0 ? suppliers : s.candidates).map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
        </div>
        <ul>{x.lines.filter((l) => !l.removed).map((l) => <Line key={l.n} line={l} currency={s.currency} busy={busy} answer={(pick) => review({ lines: { [l.n]: pick } })} />)}</ul>
        {general.map((p) => <p key={p} className="text-sm text-amber-800">{p}.</p>)}
        <p className="text-right text-sm font-semibold tabular-nums text-slate-900">Total {cash(x.total, s.currency)}</p>
        <div className="flex flex-wrap items-end gap-3">
          <Field label="Add a product"><input className={`${input} w-56`} placeholder="60 la fuerza 750" value={add} onChange={(e) => setAdd(e.target.value)} /></Field>
          <button type="button" className={btnLight} disabled={busy || add.trim().length < 2} onClick={() => { review({ add: add.trim() }); setAdd(''); }}>Add</button>
          <Field label="I want it by"><input type="date" className={input} disabled={busy} value={x.wanted_by} onChange={(e) => review({ wanted_by: e.target.value })} /></Field>
          <Field label="Deliver to"><input className={`${input} w-80 max-w-full`} disabled={busy} maxLength={300} placeholder="Warehouse address, or We will pick it up" value={shipTo} onChange={(e) => setShipTo(e.target.value)}
            onBlur={() => { if (shipTo.trim() !== (x.ship_to ?? '')) review({ ship_to: shipTo.trim() }); }} /></Field>
          <Field label="Note to the supplier"><input className={`${input} w-64`} disabled={busy} maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} onBlur={() => { if (note.trim() !== x.note) review({ note: note.trim() }); }} /></Field>
        </div>
        {send(`Approve and send ${cash(x.total, s.currency)}`)}
        <div className="flex flex-wrap items-center gap-4">
          <details className="text-xs text-slate-600"><summary className="cursor-pointer">What you wrote</summary><pre className="mt-1 whitespace-pre-wrap font-sans">{o.typed_text}</pre></details>
          <button type="button" className="ml-auto text-xs text-slate-600 underline" disabled={busy} onClick={cancel}>Remove this order</button>
        </div>
      </div>
    </Panel>
  );
}

function Settings({ data, onDone, reload }: { data: SupplierOrdersData; onDone: Done; reload: () => void }) {
  const [f, setF] = useState<OrderSettings>(data.settings);
  const ok = Number.isInteger(f.proforma_days) && f.proforma_days >= 1 && f.proforma_days <= 60;
  return (
    <Panel title="Settings">
      <div className="space-y-3 text-sm text-slate-800">
        <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" checked={f.send_on} onChange={(e) => setF({ ...f, send_on: e.target.checked })} />
          <span>Send through QuickBooks after I approve<span className="block text-xs text-slate-600">Makes the purchase order and emails it to the supplier, asking for the proforma.</span></span></label>
        <Field label="Days to wait before writing a follow-up"><input type="number" min={1} max={60} className={`${input} w-24`} value={f.proforma_days || ''} onChange={(e) => setF({ ...f, proforma_days: Number(e.target.value) })} /></Field>
        <button type="button" className={btn} disabled={!ok} onClick={() => api.saveSettings(f).then(() => { onDone(null, 'Saved.'); reload(); }).catch((e) => onDone(errorText(e), null))}>Save settings</button>
      </div>
    </Panel>
  );
}

export function SupplierOrders() {
  const [data, setData] = useState<SupplierOrdersData | null>(null);
  const [suppliers, setSuppliers] = useState<{ id: string; name: string }[]>([]);
  const [text, setText] = useState('');
  const [ref, setRef] = useState(() => crypto.randomUUID());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const done: Done = (e, m) => { setError(e); setMessage(m); };
  const load = useCallback(() => { api.list().then(setData).catch((e) => setError(errorText(e))); }, []);
  useEffect(() => { load(); api.suppliers().then((r) => setSuppliers(r.suppliers)).catch(() => setSuppliers([])); }, [load]);
  const write = () => {
    setBusy(true); done(null, null);
    api.write(text, ref).then(() => { setText(''); setRef(crypto.randomUUID()); }).catch((e) => setError(errorText(e))).finally(() => { setBusy(false); load(); });
  };
  return (
    <div className="space-y-4">
      <div><h1 className="text-xl font-semibold text-slate-900">Supplier Orders</h1><p className="text-sm text-slate-600">Write a new order in your own words. You approve it, QuickBooks sends it, and the supplier is asked for its proforma.</p></div>
      <Notice error={error} message={message} />
      <Panel title="New order">
        <label className="block text-sm text-slate-800">Which supplier, how many cases, which products
          <textarea rows={3} className={`${input} mt-1 w-full`} value={text} placeholder="Order from Santo Faro 120 gold 1.75, 60 blanco 750" onChange={(e) => setText(e.target.value)} /></label>
        <button type="button" className={`${btn} mt-2`} disabled={busy || text.trim().length < 3} onClick={write}>{busy ? 'Reading…' : 'Read it'}</button>
      </Panel>
      {!data && !error && <p role="status" className="text-sm text-slate-500">Loading…</p>}
      {data?.orders.map((o) => <Order key={o.id} order={o} sending={data.sending} today={data.today} suppliers={suppliers} reload={load} onDone={done} />)}
      {data && data.done.length > 0 && (
        <Panel title="Proforma received"><ul className="text-sm text-slate-800">{data.done.map((o) => <li key={o.id} className="border-t border-slate-100 py-2">{o.supplier} · {o.number} · {cash(o.total, o.result?.supplier.currency)} · {o.received_on && day(o.received_on)}</li>)}</ul></Panel>)}
      {data && <Settings key={JSON.stringify(data.settings)} data={data} onDone={done} reload={load} />}
    </div>
  );
}
