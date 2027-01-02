import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from '../../lib/api';
import { ConnectQuickBooks } from '../../components/ui/ConnectQuickBooks';
import { isQuickBooksNotConnected } from '../../lib/quickbooks';
import {
  salesOps, type EntryOrder, type LineChoice, type MatchLine, type MatchStatus, type OrderChoices, type OrderEntryData, type OrderMatch,
} from '../../lib/salesOps';
import { CustomerPicker, OrderProductPicker } from '../../components/ui/Picker';
import { tl, useT } from '../../lib/i18n';
import { OrderBuilder } from './OrderBuilder';
import { OrderPanel } from './OrderPanel';
import { btn, btnLight, errText, input, isQty } from './orderUi';

const FROM: Record<string, string> = { email: 'Email', rep: 'Sales rep', phone: 'Phone', shopify: 'Shopify', manual: 'Typed in' };
const MARK: Record<MatchStatus, { text: string; className: string }> = {
  matched: { text: 'Found', className: 'bg-emerald-50 text-emerald-700' },
  assumed: { text: 'Please check', className: 'bg-amber-50 text-amber-800' },
  unclear: { text: 'Pick one', className: 'bg-red-50 text-red-700' },
};
const clock = (value: string) => {
  const [h, m] = value.split(':').map(Number);
  return `${h % 12 || 12}:${String(m).padStart(2, '0')} ${h < 12 ? 'AM' : 'PM'}`;
};
const when = (iso: string) => new Date(iso).toLocaleString([], { weekday: 'short', hour: 'numeric', minute: '2-digit' });

function Mark({ status }: { status: MatchStatus }) {
  return <span className={`whitespace-nowrap rounded px-1.5 py-0.5 text-xs font-semibold ${MARK[status].className}`}>{MARK[status].text}</span>;
}

type Change = (choices: OrderChoices) => void;

/** What was understood: the customer with address, then each product. Prices only for order entry. */
export function Understood({ match, onChange, prices, busy, rep }: { match: OrderMatch; onChange: Change; prices: boolean; busy?: boolean; rep?: string }) {
  useT();
  const c = match.customer;
  const [changing, setChanging] = useState(false);
  const line = (n: number, choice: LineChoice) => onChange({ lines: { [n]: choice } });
  const pickCustomer = (id: string) => { setChanging(false); onChange({ customer_id: id }); };
  return (
    <div className="space-y-3 text-sm text-slate-800">
      <div className="space-y-2 rounded-lg bg-slate-50 p-3">
        <div className="flex flex-wrap items-center gap-2">
          <Mark status={c.status} />
          {c.name ? <b className="text-base">{c.name}</b> : <span>{tl('Customer', 'Cliente')}: “{c.asked || tl('not written', 'no escrito')}”</span>}
          {c.status === 'assumed' && <button type="button" disabled={busy} className={btnLight} onClick={() => onChange({ customer_ok: true })}>{tl('Yes, this customer', 'Sí, este cliente')}</button>}
          {c.status === 'matched' && !changing && <button type="button" disabled={busy} className="text-xs font-semibold text-slate-600 underline" onClick={() => setChanging(true)}>{tl('Change customer', 'Cambiar cliente')}</button>}
        </div>
        {c.name && <dl className="grid gap-x-4 gap-y-1 sm:grid-cols-[auto_1fr]">
          {([[tl('Address', 'Dirección'), c.address || tl('none in QuickBooks', 'no está en QuickBooks')], [tl('Phone', 'Teléfono'), c.phone], [tl('Email', 'Correo'), c.email], [tl('Sales rep', 'Vendedor'), rep]] as const)
            .filter(([, value]) => value).map(([label, value]) => <div key={label} className="contents"><dt className="text-xs text-slate-500 sm:pt-0.5">{label}</dt><dd className="break-words">{value}</dd></div>)}
        </dl>}
        {c.status !== 'matched' && c.note && <p className="text-xs text-amber-800">{c.note}</p>}
        {(c.status !== 'matched' || changing) && <>
          {c.candidates.length > 0 && c.status !== 'matched' && <div className="flex flex-wrap gap-2" role="group" aria-label={tl('Customers it could be', 'Clientes posibles')}>
            {c.candidates.filter((x) => x.customer_id !== c.customer_id).map((x) => <button key={x.customer_id} type="button" disabled={busy} className={`${btnLight} text-left`} onClick={() => pickCustomer(x.customer_id)}>{x.name} — {x.address || tl('no address', 'sin dirección')}</button>)}
          </div>}
          <CustomerPicker label={tl('Pick the customer', 'Elegir el cliente')} value="" clearOnPick disabled={busy} className="w-full max-w-md" onPick={(x) => x && pickCustomer(x.id)} />
        </>}
      </div>
      <div className="overflow-x-auto">
        <table className={`w-full text-left ${prices ? 'min-w-[640px]' : ''}`} aria-label="Products on this order">
          <thead><tr className="text-xs text-slate-500">
            <th className="py-1 pr-2">{tl('Quantity', 'Cantidad')}</th>{prices && <th className="pr-2">{tl('Item number', 'Código')}</th>}<th className="pr-2">{tl('Our product', 'Nuestro producto')}</th>
            {prices && <><th className="pr-2">{tl('They wrote', 'Escribieron')}</th><th className="pr-2 text-right">{tl('Price', 'Precio')}</th><th className="text-right">Total</th></>}<th />
          </tr></thead>
          <tbody>
            {match.lines.filter((l) => !l.removed).map((l) => (
              <LineRow key={l.n} line={l} prices={prices} busy={busy} onChange={(choice) => line(l.n, choice)} />
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function LineRow({ line: l, prices, busy, onChange }: { line: MatchLine; prices: boolean; busy?: boolean; onChange: (choice: LineChoice) => void }) {
  const [qty, setQty] = useState(l.qty ?? '');
  const [price, setPrice] = useState('');
  const [changing, setChanging] = useState(false);
  const pickItem = (id: string) => { setChanging(false); onChange({ item_id: id }); };
  useEffect(() => { setQty(l.qty ?? ''); }, [l.qty]);
  const name = l.asked || 'this line';
  const saveQty = () => { if (qty.trim() && qty.trim() !== l.qty) onChange({ qty: qty.trim() }); };
  return (
    <tr className="border-t border-slate-100 align-top">
      <td className="py-2 pr-2">
        <input aria-label={`Quantity for ${name}`} inputMode="decimal" disabled={busy} className={`${input} w-16`} value={qty}
          onChange={(e) => setQty(e.target.value)} onBlur={saveQty} onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); saveQty(); } }} />
      </td>
      {prices && <td className="py-2 pr-2 font-semibold">{l.sku || (l.item_id ? tl('none in QuickBooks', 'no está en QuickBooks') : '—')}</td>}
      <td className="py-2 pr-2">
        <div className="flex flex-wrap items-center gap-2">
          <Mark status={l.status} />
          {l.item_name && <span>{l.item_name}</span>}
          {l.status === 'assumed' && <button type="button" disabled={busy} className={btnLight} onClick={() => onChange({ ok: true })}>Yes</button>}
          {l.status === 'matched' && !changing && <button type="button" disabled={busy} aria-label={tl(`Change the product for ${name}`, `Cambiar el producto de ${name}`)} className="text-xs font-semibold text-slate-600 underline" onClick={() => setChanging(true)}>{tl('Change', 'Cambiar')}</button>}
        </div>
        {(l.status !== 'matched' || changing) && <div className="mt-1 space-y-2">
          {l.status !== 'matched' && l.candidates.length > 0 && <div className="flex flex-wrap gap-2" role="group" aria-label={tl(`Products it could be for ${name}`, `Productos posibles para ${name}`)}>
            {l.candidates.filter((x) => x.item_id !== l.item_id).map((x) => <button key={x.item_id} type="button" disabled={busy} className={`${btnLight} text-left`} onClick={() => pickItem(x.item_id)}>{x.name}{x.sku ? ` (${x.sku})` : ''}</button>)}
          </div>}
          <OrderProductPicker label={tl(`Pick the product for ${name}`, `Elegir el producto de ${name}`)} placeholder={tl('Find a product', 'Buscar producto')} value="" clearOnPick inTable disabled={busy} className="w-full max-w-xs" onPick={(x) => x && pickItem(x.id)} />
        </div>}
        {!prices && <p className="mt-1 text-xs text-slate-600">You wrote “{l.asked}”{l.sku ? ` · item ${l.sku}` : ''}</p>}
        {l.issues.filter(() => l.status !== 'matched' || prices).map((issue) => <p key={issue} className="mt-1 text-xs text-amber-800">{issue}</p>)}
        {prices && l.price_status === 'differs' && l.their_price && l.our_price && (
          <div className="mt-1 flex flex-wrap gap-2">
            <button type="button" disabled={busy} className={btnLight} onClick={() => onChange({ price: l.our_price! })}>Use ours ${l.our_price}</button>
            <button type="button" disabled={busy} className={btnLight} onClick={() => onChange({ price: l.their_price! })}>Use theirs ${l.their_price}</button>
          </div>
        )}
        {prices && l.price_status === 'missing' && l.item_id && (
          <div className="mt-1 flex gap-2">
            <input aria-label={`Price for ${name}`} inputMode="decimal" placeholder="Price" className={`${input} w-24`} value={price} onChange={(e) => setPrice(e.target.value)} />
            <button type="button" disabled={busy || !price.trim()} className={btnLight} onClick={() => onChange({ price: price.trim() })}>Save price</button>
          </div>
        )}
      </td>
      {prices && <><td className="py-2 pr-2 text-slate-600">{l.asked}</td><td className="py-2 pr-2 text-right tabular-nums">{l.price ? `$${l.price}` : '—'}</td>
        <td className="py-2 text-right tabular-nums">{l.amount ? `$${l.amount}` : '—'}</td></>}
      <td className="py-2 pl-2 text-right">
        <button type="button" disabled={busy} aria-label={`Remove ${name}`} className="text-xs font-semibold text-slate-600 underline" onClick={() => onChange({ remove: true })}>Remove</button>
      </td>
    </tr>
  );
}

const merge = (a: OrderChoices, b: OrderChoices): OrderChoices => {
  const lines = { ...a.lines };
  Object.entries(b.lines ?? {}).forEach(([n, choice]) => { lines[n] = { ...lines[n], ...choice }; });
  return { ...a, ...b, lines };
};

/** For order entry only: paste a message that did not come by email, check what was understood, then send it on. */
function PasteOrder({ onSent }: { onSent: () => void }) {
  const [text, setText] = useState('');
  const [date, setDate] = useState('');
  const [choices, setChoices] = useState<OrderChoices>({});
  const [match, setMatch] = useState<OrderMatch | null>(null);
  const [ref, setRef] = useState(() => crypto.randomUUID());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [sent, setSent] = useState<string | null>(null);
  const call = (picked: OrderChoices, send: boolean) => {
    setBusy(true); setError(null); setSent(null);
    salesOps.requestOrder({ text, source_ref: ref, source: 'phone', requested_date: date || null, choices: picked, send })
      .then((r) => {
        if (!r.sent) { setMatch(r.match); return; }
        setSent(`Sent to order entry${r.match.customer.name ? ` for ${r.match.customer.name}` : ''}.`);
        setText(''); setDate(''); setMatch(null); setChoices({}); setRef(crypto.randomUUID()); onSent();
      })
      .catch((e) => setError(errText(e))).finally(() => setBusy(false));
  };
  const change: Change = (more) => { const next = merge(choices, more); setChoices(next); call(next, false); };
  const send = () => {
    if (!match) return;
    // Send exactly what is on the screen, so nothing is worked out differently later.
    const seen: OrderChoices = { ...choices, lines: { ...choices.lines } };
    if (match.customer.customer_id) seen.customer_id = match.customer.customer_id;
    match.lines.forEach((l) => { if (l.item_id && !l.removed) seen.lines![l.n] = { ...seen.lines![l.n], item_id: l.item_id }; });
    call(seen, true);
  };
  const open = match && (match.customer.status === 'unclear' || match.lines.some((l) => !l.removed && l.status === 'unclear'));
  return (
    <OrderPanel title={tl('Paste a message with an order', 'Pegar un mensaje con un pedido')}>
      <div className="space-y-3">
        {error && <div role="alert" className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-700">{error}</div>}
        {sent && <p role="status" className="rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-sm text-emerald-800">{sent}</p>}
        <label className="block text-sm font-medium text-slate-800">{tl('From a text message or a note. It is organized like an email order', 'De un mensaje de texto o una nota. Se organiza como un pedido por correo')}
          <textarea rows={3} className={`${input} mt-1 w-full`} value={text} placeholder="ABC Liquors in Ozone Park 2 la fuerza 1.5, 2 la fuerza 375 and 5 la fuerza"
            onChange={(e) => { setText(e.target.value); setMatch(null); setChoices({}); }} />
        </label>
        <label className="flex flex-wrap items-center gap-2 text-sm text-slate-800">Wanted by (if you know)
          <input type="date" className={input} value={date} onChange={(e) => setDate(e.target.value)} /></label>
        {!match && <button type="button" className={btn} disabled={busy || text.trim().length < 3} onClick={() => call({}, false)}>{busy ? 'Reading…' : 'Read my order'}</button>}
        {match && (<>
          <p className="text-sm font-semibold text-slate-900">Is this right?</p>
          <Understood match={match} prices={false} busy={busy} onChange={change} />
          {open && <p className="text-sm text-amber-800">Pick what is missing. If you are not sure, send it anyway and order entry will ask you.</p>}
          <button type="button" className={btn} disabled={busy} onClick={send}>{busy ? 'Working…' : open ? 'Send anyway' : 'Yes, send to order entry'}</button>
        </>)}
      </div>
    </OrderPanel>
  );
}

function EntrySettings({ data, onSaved, onError }: { data: OrderEntryData; onSaved: () => void; onError: (m: string) => void }) {
  const [on, setOn] = useState(data.settings!.collect_on);
  const [times, setTimes] = useState(data.settings!.collect_times);
  const [desk, setDesk] = useState(data.settings!.send_desk_orders);
  const [reps, setReps] = useState(data.settings!.send_rep_orders);
  const [route, setRoute] = useState(data.settings!.field_order_route ?? 'queue');
  const [email, setEmail] = useState(data.settings!.field_order_email ?? '');
  const validEmail = /^[^@,;<>\s]+@[^@,;<>\s]+\.[^@,;<>\s]+$/.test(email.trim());
  const [note, setNote] = useState<string | null>(null);
  const edit = data.can_edit_settings;
  const save = () => {
    setNote(null);
    salesOps.saveEntrySettings({ collect_on: on, collect_times: times.filter(Boolean), send_desk_orders: desk, send_rep_orders: reps, field_order_route: route, field_order_email: email.trim() }).then(() => { setNote('Saved.'); onSaved(); }).catch((e) => onError(errText(e)));
  };
  return (
    <OrderPanel title="Settings">
      <div className="space-y-3 text-sm text-slate-800">
        <label className="flex items-start gap-2">
          <input type="checkbox" className="mt-1" disabled={!edit} checked={on} onChange={(e) => setOn(e.target.checked)} />
          <span>Gather orders by itself at these times
            <span className="block text-xs text-slate-600">Reads new emails for orders (text, PDF, Excel and photos) with Lola’s AI, and adds what the reps sent.</span></span>
        </label>
        <div className="flex flex-wrap items-center gap-2">
          {times.map((value, i) => (
            <span key={i} className="flex items-center gap-1">
              <input type="time" aria-label={`Time ${i + 1}`} disabled={!edit} className={input} value={value}
                onChange={(e) => setTimes(times.map((x, j) => (j === i ? e.target.value : x)))} />
              {edit && times.length > 1 && <button type="button" aria-label={`Remove time ${i + 1}`} className="px-1 text-slate-600" onClick={() => setTimes(times.filter((_, j) => j !== i))}>✕</button>}
            </span>
          ))}
          {edit && times.length < 6 && <button type="button" className={btnLight} onClick={() => setTimes([...times, '09:00'])}>Add a time</button>}
        </div>
        <fieldset className="space-y-2 border-t border-line pt-3">
          <legend className="font-medium">Field sales order destination</legend>
          <label className="block">Route
            <select aria-label="Field sales order destination" className={input+' ml-2'} value={route} disabled={!edit} onChange={e=>setRoute(e.target.value as typeof route)}>
              <option value="queue">Sales Desk review only</option>
              <option value="email">Email</option>
              <option value="quickbooks">QuickBooks estimate</option>
            </select>
          </label>
          {route==='email' && <label className="block">Send order requests to
            <input aria-label="Order recipient email" type="email" className={input+' ml-2 w-full max-w-md'} placeholder="orders@yourcompany.com" value={email} disabled={!edit} onChange={e=>setEmail(e.target.value)}/>
            <span className="block text-xs text-muted">New field requests create an email for authorized review and approval. The existing delivery safeguards remain active.</span>
          </label>}
          {route==='quickbooks' && <p className="text-xs text-muted">Requests go to Sales Desk for authorized QuickBooks estimate creation. Enable the rep-order switch below and connect a supported QuickBooks company.</p>}
          <p className="text-xs text-muted">The destination is captured on each new request; reps cannot change it.</p>
        </fieldset>
        <fieldset className="space-y-2">
          <legend className="font-medium">One-click entry into QuickBooks</legend>
          <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" disabled={!edit} checked={desk} onChange={(e) => setDesk(e.target.checked)} />
            <span>Orders from customers (email and phone)</span></label>
          <label className="flex items-start gap-2"><input type="checkbox" className="mt-1" disabled={!edit} checked={reps} onChange={(e) => setReps(e.target.checked)} />
            <span>Orders from sales reps</span></label>
          <p className="text-xs text-slate-600">On: order entry reviews an order and one press makes the estimate in QuickBooks. An estimate does not bill the customer or change stock. Off: use the order sheet.</p>
          {(['desk', 'rep'] as const).some((k) => data.quickbooks && !data.quickbooks[k].on && data.settings![k === 'desk' ? 'send_desk_orders' : 'send_rep_orders']) && (
            <p className="text-xs text-amber-800">{data.quickbooks!.desk.why || data.quickbooks!.rep.why}. Orders wait on the sheet until then.</p>)}
        </fieldset>
        {edit ? <button type="button" className={btn} disabled={route==='email'&&!validEmail} onClick={save}>Save settings</button>
          : <p className="text-xs text-slate-600">A manager or the owner can change these.</p>}
        {note && <span role="status" className="ml-2 text-emerald-700">{note}</span>}
      </div>
    </OrderPanel>
  );
}

function OrderCard({ order, canSend, onSaved, onError }: { order: EntryOrder; canSend: boolean; onSaved: () => void; onError: (m: string | null) => void }) {
  const [busy, setBusy] = useState(false);
  const [add, setAdd] = useState<{ id: string; name: string } | null>(null);
  const [addQty, setAddQty] = useState('1');
  const [emailNote, setEmailNote] = useState('');
  const emailRouted = order.asked?.field_dispatch?.mode === 'email';
  const m = order.match_result;
  const run = (p: Promise<unknown>) => { setBusy(true); onError(null); p.then(onSaved).catch((e) => onError(errText(e))).finally(() => setBusy(false)); };
  const review = (choices: OrderChoices) => run(salesOps.reviewOrder(order.id, choices));
  const name = m?.customer.name || order.account_name || m?.customer.asked || 'Customer not known';
  return (
    <li className="py-4" aria-label={`Order for ${name}`}>
      <div className="mb-2 flex flex-wrap items-center gap-2 text-sm">
        <span className="font-semibold text-slate-900">{name}</span>
        <span className="rounded bg-slate-100 px-1.5 py-0.5 text-xs text-slate-700">{order.assigned_rep_id ? 'Sales rep' : FROM[order.source] ?? order.source}</span>
        {emailRouted && <span className="rounded bg-blue-50 px-1.5 py-0.5 text-xs text-blue-800">Email route</span>}
        {order.po_number && <span className="rounded bg-slate-100 px-1.5 py-0.5 text-xs text-slate-700">PO {order.po_number}</span>}
        {order.requested_date && <span className="text-xs text-slate-600">Wanted by {order.requested_date}</span>}
        <span className="text-xs text-slate-600">{when(order.created_at)}</span>
        {order.check_back === 'confirmed' && <span className="rounded bg-emerald-50 px-1.5 py-0.5 text-xs font-semibold text-emerald-700">Rep confirmed</span>}
        {m && <span className={`ml-auto rounded px-2 py-0.5 text-xs font-semibold ${m.ready ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-800'}`}>
          {m.ready ? `Ready — $${m.total}` : `${m.problems.length} to check`}</span>}
      </div>
      {!m && <p className="text-sm text-slate-600">Not matched yet. It will be matched at the next gathering, or press Gather orders now.</p>}
      {m?.repeat && !m.ready && m.problems.includes(m.repeat) && (
        <p className="mb-2 flex flex-wrap items-center gap-2 text-sm text-amber-800">{m.repeat}
          <button type="button" disabled={busy} className={btnLight} onClick={() => review({ not_repeat: true })}>It is a new order</button></p>
      )}
      {m?.incomplete && !m.ready && m.problems.includes(m.incomplete) && (
        <p className="mb-2 flex flex-wrap items-center gap-2 text-sm text-amber-800">{m.incomplete}
          <button type="button" disabled={busy} className={btnLight} onClick={() => review({ complete_ok: true })}>I checked, nothing is missing</button></p>
      )}
      {m && <Understood match={m} prices busy={busy} rep={order.customer_rep} onChange={review} />}
      {order.asked?.picked && order.notes && <p className="mt-2 rounded-lg bg-amber-50 p-2 text-sm text-amber-900"><b>{tl('Note', 'Nota')}:</b> {order.notes}</p>}
      {order.entry_note && <p role="alert" className="mt-1 text-sm text-red-700">{order.entry_note}</p>}
      {order.intake_warnings.map((w) => <p key={w} className="mt-1 text-xs text-amber-800">{w}</p>)}
      {m && (
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <OrderProductPicker label={tl(`Add a product to ${name}`, `Agregar un producto a ${name}`)} placeholder={tl('Add a product', 'Agregar un producto')} value={add?.id ?? ''} valueName={add?.name} disabled={busy} onPick={setAdd} />
          <input aria-label={tl(`Quantity to add to ${name}`, `Cantidad para agregar a ${name}`)} inputMode="decimal" className={`${input} w-16`} value={addQty} onChange={(e) => setAddQty(e.target.value)} />
          <button type="button" className={btnLight} disabled={busy || !add || !isQty(addQty)} onClick={() => { review({ add_item: { item_id: add!.id, qty: addQty.trim() } }); setAdd(null); setAddQty('1'); }}>{tl('Add', 'Agregar')}</button>
          <span className="ml-auto flex flex-wrap gap-2">
            <button type="button" className={btnLight} disabled={busy} onClick={() => run(salesOps.setStatus(order.id, { status: 'cancelled' }))}>Cancel order</button>
            {emailRouted ? <button type="button" className={btn} disabled={busy} onClick={() => {
              setBusy(true); setEmailNote(''); onError(null);
              api.post(`/api/sales-ops/order-entry/${order.id}/prepare-email`, {}).then(()=>setEmailNote('Email draft exists in Pending Approvals. No email sent yet.')).catch(e=>onError(errText(e))).finally(()=>setBusy(false));
            }}>Prepare / retry email draft</button> :
            <button type="button" className={canSend ? btnLight : btn} disabled={busy || !m.ready} onClick={() => run(salesOps.enteredByHand(order.id))}>I typed it into QuickBooks</button>}
            {emailNote && <span role="status" className="text-xs text-muted">{emailNote}</span>}
            {canSend && <button type="button" className={btn} disabled={busy || !m.ready} onClick={() => run(salesOps.enterOrder(order.id, m.total).finally(onSaved))}>
              {busy ? 'Working…' : 'Enter in QuickBooks'}</button>}
          </span>
        </div>
      )}
      {order.raw_excerpt && (
        <details className="mt-2 text-xs text-slate-600"><summary className="cursor-pointer">Original message</summary>
          {order.notes && <p className="mt-1">{order.notes}</p>}
          <pre className="mt-1 whitespace-pre-wrap font-sans">{order.raw_excerpt}</pre></details>
      )}
    </li>
  );
}

function MyRequests({ orders }: { orders: EntryOrder[] }) {
  return (
    <OrderPanel title={tl('Waiting in order entry', 'Esperando en entrada de pedidos')}>
      {orders.length === 0 && <p className="text-sm text-slate-600">{tl('None of your orders are waiting.', 'Ninguno de sus pedidos está esperando.')}</p>}
      <ul className="divide-y divide-slate-100 text-sm text-slate-800">
        {orders.map((o) => (
          <li key={o.id} className="py-2">
            <b>{o.match_result?.customer.name || tl('Customer being checked', 'Cliente en revisión')}</b> <span className="text-xs text-slate-600">{when(o.created_at)}</span>
            <div>{(o.match_result?.lines ?? []).filter((l) => !l.removed).map((l) => `${l.qty ?? '?'} × ${l.item_name || l.asked}`).join(', ')}</div>
            {o.asked?.field_dispatch?.mode === 'email' && <p className="text-xs text-muted">Email route · Sales Desk confirms delivery</p>}
            {o.intake_warnings?.map((w,i)=><p key={i} className="text-xs text-amber-800">{w}</p>)}
          </li>
        ))}
      </ul>
    </OrderPanel>
  );
}

export function OrderEntry() {
  const [data, setData] = useState<OrderEntryData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notConnected, setNotConnected] = useState(false);
  const [gathering, setGathering] = useState(false);
  const [entering, setEntering] = useState<string | null>(null);
  const timer = useRef<number>();
  const load = useCallback(() => salesOps.entry().then((d) => { setData(d); return d; })
    .catch((e) => { setNotConnected(isQuickBooksNotConnected(e)); setError(errText(e)); return null; }), []);
  useEffect(() => { void load(); return () => window.clearTimeout(timer.current); }, [load]);
  if (notConnected) return <ConnectQuickBooks />;
  if (!data) return error ? <div role="alert" className="text-sm text-red-700">{error}</div> : <p className="text-sm text-slate-600">Loading…</p>;

  const gather = () => {
    setError(null); setGathering(true);
    const before = data.last_result?.at;
    const beforeError = data.last_error;
    let tries = 0;
    const look = () => {
      tries += 1;
      void load().then((d) => {
        if (d && (d.last_result?.at !== before || d.last_error !== beforeError)) setGathering(false);
        else if (tries >= 60) { setGathering(false); setError('Still gathering. Come back to this page in a few minutes.'); }
        else timer.current = window.setTimeout(look, 5000);
      });
    };
    salesOps.collectOrders().then(() => { timer.current = window.setTimeout(look, 3000); }).catch((e) => { setGathering(false); setError(errText(e)); });
  };
  const sheet = () => {
    setError(null);
    salesOps.orderSheet().then((blob) => {
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url; link.download = `Orders ${new Date().toLocaleDateString('en-CA')}.xlsx`; link.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
    }).catch((e) => setError(errText(e)));
  };
  const alert = error && <div role="alert" className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-700">{error}</div>;
  if (!data.can_enter) {
    return <div className="space-y-4">{alert}<OrderBuilder rep onSent={() => void load()} /><MyRequests orders={data.orders} /></div>;
  }
  const ready = data.orders.filter((o) => o.match_result?.ready).length;
  const canSend = (o: EntryOrder) => (!o.asked?.field_dispatch || o.asked.field_dispatch.mode === 'quickbooks') && Boolean(data.quickbooks?.[o.assigned_rep_id || o.source === 'rep' ? 'rep' : 'desk'].on);
  const sendable = data.orders.filter((o) => o.match_result?.ready && canSend(o));
  const enterAll = async () => {
    setError(null);
    const failed: string[] = [];
    for (const [i, o] of sendable.entries()) {
      setEntering(`Entering ${i + 1} of ${sendable.length}…`);
      try { await salesOps.enterOrder(o.id, o.match_result!.total); } catch (e) { failed.push(`${o.match_result!.customer.name}: ${errText(e)}`); }
    }
    setEntering(null);
    await load();
    if (failed.length) setError(`Not entered. ${failed.join(' · ')}`);
  };
  const times = data.settings!.collect_times.map(clock).join(' and ');
  return (
    <div className="space-y-4">
      {alert}
      {data.last_error && <div role="alert" className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">{data.last_error}</div>}
      <OrderPanel title={`Orders waiting: ${data.orders.length}`} actions={<>
        {sendable.length > 1 && <button type="button" className={btn} disabled={entering !== null} onClick={() => void enterAll()}>
          {entering ?? `Enter all ${sendable.length} ready orders in QuickBooks`}</button>}
        <button type="button" className={btnLight} disabled={gathering} onClick={gather}>{gathering ? 'Gathering…' : 'Gather orders now'}</button>
        <button type="button" className={btnLight} disabled={!data.orders.some((o) => o.match_result)} onClick={sheet}>Download order sheet</button>
      </>}>
        <p className="text-sm text-slate-600">
          {ready} ready, {data.orders.length - ready} to check.{' '}
          {data.settings!.collect_on ? `Gathered every day at ${times}.${data.next_collection ? ` Next: ${when(data.next_collection)}.` : ''}` : 'Automatic gathering is off.'}
          {data.last_result && ` Last: ${when(data.last_result.at)}, ${data.last_result.new} new from email.`}
          {data.last_result?.email === 'not_connected' && ' No mailbox is connected.'}
        </p>
        <ul className="mt-2 divide-y divide-slate-200">
          {data.orders.map((o) => <OrderCard key={o.id} order={o} canSend={canSend(o) && entering === null} onSaved={() => void load()} onError={setError} />)}
        </ul>
      </OrderPanel>
      {(data.entered?.length ?? 0) > 0 && (
        <OrderPanel title="Recently entered">
          <ul className="divide-y divide-slate-100 text-sm text-slate-800">
            {data.entered!.map((o) => (
              <li key={o.id} className="flex flex-wrap items-center gap-x-3 py-2">
                <b>{o.account_name}</b><span className="tabular-nums">{o.match_result ? `$${o.match_result.total}` : ''}</span>
                <span className="text-slate-600">{o.entry_state === 'entered' ? `QuickBooks estimate ${o.qb_estimate_number}` : 'Typed in by hand'}, {when(o.entered_at)}</span>
                {o.entry_note && <span className="text-amber-800">{o.entry_note}</span>}
              </li>
            ))}
          </ul>
        </OrderPanel>
      )}
      <OrderBuilder rep={false} onSent={() => void load()} />
      <PasteOrder onSent={() => void load()} />
      <EntrySettings key={JSON.stringify(data.settings)} data={data} onSaved={() => void load()} onError={setError} />
    </div>
  );
}
