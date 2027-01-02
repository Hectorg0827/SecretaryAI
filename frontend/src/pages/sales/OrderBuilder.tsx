import { useEffect, useRef, useState } from 'react';
import { Minus, Plus, RotateCcw, X } from 'lucide-react';
import { CustomerPicker, OrderProductPicker } from '../../components/ui/Picker';
import { formatDate, tl, useT } from '../../lib/i18n';
import { salesOps, type OrderStart } from '../../lib/salesOps';
import { OrderPanel } from './OrderPanel';
import { btn, btnLight, errText, input, isQty } from './orderUi';

interface Line { item_id: string; name: string; sku: string; qty: string }
const FIRST = 8;

function Quantity({ line, onChange }: { line: Line; onChange: (qty: string) => void }) {
  // Only the whole part moves, so 2.5 becomes 3.5 exactly.
  const step = (by: number) => {
    const [whole, part] = (isQty(line.qty) ? line.qty.trim() : '0').split('.');
    const next = parseInt(whole, 10) + by;
    onChange(next < 1 ? '1' : part ? `${next}.${part}` : String(next));
  };
  const round = 'inline-flex size-11 shrink-0 items-center justify-center rounded-lg border border-slate-300 bg-white text-slate-700 disabled:opacity-40';
  return <span className="flex items-center gap-1">
    <button type="button" className={round} disabled={!(Number(line.qty) > 1)} aria-label={tl(`One less ${line.name}`, `Uno menos de ${line.name}`)} onClick={() => step(-1)}><Minus size={16} /></button>
    <input aria-label={tl(`Quantity of ${line.name}`, `Cantidad de ${line.name}`)} inputMode="decimal" className={`${input} h-11 w-16 text-center text-base`} value={line.qty}
      aria-invalid={!isQty(line.qty)} onFocus={(e) => e.target.select()} onChange={(e) => onChange(e.target.value)} />
    <button type="button" className={round} aria-label={tl(`One more ${line.name}`, `Uno más de ${line.name}`)} onClick={() => step(1)}><Plus size={16} /></button>
  </span>;
}

/** Pick the customer, tap what they usually buy, search for anything else, send it to order entry. */
export function OrderBuilder({ rep, onSent }: { rep: boolean; onSent: () => void }) {
  const { lang } = useT();
  const [customer, setCustomer] = useState<{ id: string; name: string } | null>(null);
  const [start, setStart] = useState<OrderStart | null>(null);
  const [lines, setLines] = useState<Line[]>([]);
  const [all, setAll] = useState(false);
  const [date, setDate] = useState('');
  const [note, setNote] = useState('');
  const [ref, setRef] = useState(() => crypto.randomUUID());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [sent, setSent] = useState<string | null>(null);
  const [again, setAgain] = useState(0);
  const order = useRef<HTMLDivElement>(null);
  const id = customer?.id;

  useEffect(() => {
    setStart(null); setFailed(null); setAll(false);
    if (!id) return undefined;
    let current = true;
    salesOps.orderCustomer(id).then((s) => { if (current) setStart(s); }).catch((e) => { if (current) setFailed(errText(e)); });
    return () => { current = false; };
  }, [id, again]);

  const has = (item: string) => lines.find((l) => l.item_id === item);
  const put = (more: Line[]) => { setSent(null); setLines((old) => [...old, ...more.filter((m) => !old.some((l) => l.item_id === m.item_id))]); };
  const setQty = (item: string, qty: string) => setLines((old) => old.map((l) => (l.item_id === item ? { ...l, qty } : l)));
  const remove = (item: string) => setLines((old) => old.filter((l) => l.item_id !== item));
  const past = start?.products ?? [];
  const last = start?.last_order;
  const repeat = () => last && put(last.lines.flatMap(({ item_id, qty }) => {
    const p = past.find((x) => x.item_id === item_id);
    return p ? [{ item_id, qty, name: p.name, sku: p.sku }] : [];
  }));
  const ready = Boolean(customer && lines.length && lines.every((l) => isQty(l.qty)));
  const count = lines.length === 1 ? tl('1 product', '1 producto') : tl(`${lines.length} products`, `${lines.length} productos`);

  const send = () => {
    if (!customer || !ready || busy) return;
    setBusy(true); setError(null);
    salesOps.sendPicked({ customer_id: customer.id, items: lines.map((l) => ({ item_id: l.item_id, qty: l.qty.trim() })), note: note.trim(), source_ref: ref,
      source: rep ? 'rep' : 'phone', requested_date: date || null })
      .then((r) => {
        setSent(r.duplicate ? tl(`This order for ${customer.name} was already received. Check it in the waiting list.`, `Este pedido de ${customer.name} ya se había recibido. Revíselo en la lista de espera.`)
          : tl(`Sent to order entry for ${customer.name}.`, `Enviado a entrada de pedidos para ${customer.name}.`));
        setCustomer(null); setLines([]); setDate(''); setNote(''); setRef(crypto.randomUUID()); onSent();
      })
      .catch((e) => {
        setError(errText(e));
        // An earlier version got through. Sending again is then a new order, on purpose.
        if ((e as { status?: number }).status === 409) { setRef(crypto.randomUUID()); onSent(); }
      }).finally(() => setBusy(false));
  };

  return <OrderPanel title={rep ? tl('New order', 'Nuevo pedido') : tl('New order by phone', 'Nuevo pedido por teléfono')}>
    <div className="space-y-4 text-sm text-slate-800">
      {sent && <p role="status" className="rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-emerald-800">{sent}</p>}
      <div>
        <p className="mb-1 font-medium">1. {tl('Customer', 'Cliente')}</p>
        <CustomerPicker value={customer?.id ?? ''} valueName={customer?.name} placeholder={tl('Find a customer by name or city', 'Buscar cliente por nombre o ciudad')} disabled={busy} className="w-full max-w-xl"
          onPick={(c) => { setSent(null); if (c?.id !== customer?.id) setLines([]); setCustomer(c ? { id: c.id, name: c.name } : null); }} />
        {start && <p className="mt-2 break-words text-slate-600">{[start.customer.address || tl('No address in QuickBooks', 'Sin dirección en QuickBooks'), start.customer.phone, start.customer.email].filter(Boolean).join(' · ')}</p>}
      </div>

      {customer && <div className="grid gap-6 lg:grid-cols-[3fr_2fr]">
        <div className="min-w-0 space-y-3">
          <p className="font-medium">2. {tl('Products', 'Productos')}</p>
          <OrderProductPicker value="" clearOnPick disabled={busy} className="w-full" onPick={(p) => p && put([{ item_id: p.id, name: p.name, sku: p.detail ?? '', qty: past.find((x) => x.item_id === p.id)?.last_qty ?? '1' }])} />
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="font-semibold text-slate-900">{tl('What they buy', 'Lo que compra')}</h3>
            {last && <button type="button" className={`${btnLight} ml-auto gap-2`} disabled={busy || last.lines.every((l) => has(l.item_id))} onClick={repeat}><RotateCcw size={15} aria-hidden="true" />
              {tl(`Repeat last order (${formatDate(lang, last.day)})`, `Repetir el último pedido (${formatDate(lang, last.day)})`)}</button>}
          </div>
          {!start && !failed && <p className="text-slate-600">{tl('Reading their orders…', 'Leyendo sus pedidos…')}</p>}
          {(failed || (start && start.products === null)) && <p role="alert" className="text-amber-800">{failed ?? tl('Their past orders could not be read from QuickBooks.', 'No se pudieron leer sus pedidos anteriores de QuickBooks.')}{' '}
            {tl('You can still search for products above.', 'Aún puede buscar productos arriba.')} <button type="button" className="font-semibold underline" onClick={() => setAgain(again + 1)}>{tl('Try again', 'Reintentar')}</button></p>}
          {start?.products?.length === 0 && <p className="text-slate-600">{tl('Nothing bought in the last year. Search for products above.', 'Sin compras en el último año. Busque productos arriba.')}</p>}
          <ul className="divide-y divide-slate-100">
            {(all ? past : past.slice(0, FIRST)).map((p) => <li key={p.item_id} className="flex items-center gap-3 py-2">
              <div className="min-w-0 flex-1"><p className="font-medium text-slate-900">{p.name}</p>
                <p className="text-xs text-slate-600">{[p.sku, tl(`last time ${p.last_qty} on ${formatDate(lang, p.last_day)}`, `la última vez ${p.last_qty} el ${formatDate(lang, p.last_day)}`),
                  p.times === 1 ? tl('bought once this year', 'comprado una vez este año') : tl(`bought ${p.times} times in a year`, `comprado ${p.times} veces en un año`)].filter(Boolean).join(' · ')}</p></div>
              {has(p.item_id) ? <span className="shrink-0 text-xs font-semibold text-emerald-700">{tl('On the order', 'En el pedido')}</span>
                : <button type="button" disabled={busy} className={`${btnLight} min-h-11 shrink-0`} aria-label={tl(`Add ${p.last_qty} ${p.name}`, `Agregar ${p.last_qty} ${p.name}`)} onClick={() => put([{ item_id: p.item_id, name: p.name, sku: p.sku, qty: p.last_qty }])}>{tl(`Add ${p.last_qty}`, `Agregar ${p.last_qty}`)}</button>}
            </li>)}
          </ul>
          {past.length > FIRST && <button type="button" className="font-semibold text-accent underline" onClick={() => setAll(!all)}>{all ? tl('Show fewer', 'Mostrar menos') : tl(`Show all ${past.length}`, `Mostrar los ${past.length}`)}</button>}
          {lines.length > 0 && <button type="button" className={`${btnLight} sticky bottom-2 z-10 min-h-11 w-full lg:hidden`} onClick={() => order.current?.scrollIntoView({ behavior: 'smooth' })}>{tl(`See the order: ${count}`, `Ver el pedido: ${count}`)}</button>}
        </div>

        <div ref={order} className="min-w-0 scroll-mt-4 space-y-3 lg:border-l lg:border-slate-200 lg:pl-6">
          <p className="font-medium">3. {tl('The order', 'El pedido')}{lines.length > 0 && <span className="font-normal text-slate-600"> · {count}</span>}</p>
          {lines.length === 0 && <p className="text-slate-600">{tl('Add products to start.', 'Agregue productos para empezar.')}</p>}
          <ul className="divide-y divide-slate-100">
            {lines.map((l) => <li key={l.item_id} className="flex flex-wrap items-center gap-2 py-2">
              <div className="min-w-40 flex-1"><p className="font-medium text-slate-900">{l.name}</p>{l.sku && <p className="text-xs text-slate-600">{l.sku}</p>}</div>
              <span className="flex items-center gap-1"><Quantity line={l} onChange={(qty) => setQty(l.item_id, qty)} />
                <button type="button" className="inline-flex size-11 items-center justify-center text-slate-500" aria-label={tl(`Remove ${l.name}`, `Quitar ${l.name}`)} onClick={() => remove(l.item_id)}><X size={18} /></button></span>
              {!isQty(l.qty) && <p className="w-full text-xs text-amber-800">{tl('Enter a quantity above zero', 'Escriba una cantidad mayor que cero')}</p>}
            </li>)}
          </ul>
          <label className="flex flex-wrap items-center gap-2">{tl('Wanted by (optional)', 'Para cuándo (opcional)')}
            <input type="date" className={`${input} min-h-11`} value={date} onChange={(e) => setDate(e.target.value)} /></label>
          <label className="block">{tl('Note for order entry (optional)', 'Nota para entrada de pedidos (opcional)')}
            <textarea rows={2} maxLength={500} className={`${input} mt-1 w-full`} value={note} onChange={(e) => setNote(e.target.value)} /></label>
          {error && <div role="alert" className="rounded-lg border border-red-200 bg-red-50 p-3 text-red-700">{error}</div>}
          <button type="button" className={`${btn} min-h-11 w-full`} disabled={!ready || busy} onClick={send}>{busy ? tl('Sending…', 'Enviando…') : tl('Send to order entry', 'Enviar a entrada de pedidos')}</button>
        </div>
      </div>}
    </div>
  </OrderPanel>;
}
