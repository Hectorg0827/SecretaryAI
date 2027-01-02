import { useEffect, useRef, useState } from 'react';
import { ArrowLeft, ArrowRight, Camera, Check, ImageOff, Package, Search, X } from 'lucide-react';
import { api } from '../../lib/api';
import { tl, useT } from '../../lib/i18n';
import type { OrderMatch } from '../../lib/salesOps';
import { Button, Pill } from './fieldUi';
import './visit-workspace.css';

type Product = { id: string; sku: string; name: string; package?: string | null; image?: string | null;
  units_per_case?: number | null; case_price: string | number | null; distributor_on_hand: string | number | null; compliance?: { status: "ok" | "problem" | "unknown" } };
type History = { sku: string; name: string; previous: number | null; last: string; ytd: number | null; invoice: string };
type Snapshot = { latest: { id: string; at: string; total: number }; intervals: number; weekly_units: number | null; days_remaining: number | null };
type Motion = Record<string, Snapshot>;
type Count = { shelf: string; backroom: string; display: string; received: string; adjustment: string; verified: boolean };
type Stock = { item_id: string; requested_cases: number; on_hand: string | null; potential_backorder: string | null };
type Review = { sent: boolean; duplicate?: boolean; match: OrderMatch; stock: Stock[]; warnings: string[]; email_held?: boolean; route?: "queue"|"email"|"quickbooks" };
/** Saved text the server recognizes, so it is never translated. */
const ORDER_ONLY = `Order-only visit; no inventory counted.`;
const blank = (): Count => ({ shelf: '', backroom: '', display: '', received: '', adjustment: '', verified: false });
const integer = (v: string, signed = false) => v.trim() !== '' && Number.isInteger(Number(v)) && Number(v) >= (signed ? -1000000 : 0) && Number(v) <= 1000000;
const numberOrNull = (v: string) => v.trim() === '' ? null : Number(v);
const total = (c: Count) => [c.shelf, c.backroom, c.display].every(v => integer(v)) ? Number(c.shelf)+Number(c.backroom)+Number(c.display) : null;
const cash = (v: string | number | null | undefined) => v == null ? '—' : Number(v).toLocaleString('en-US', { style: 'currency', currency: 'USD' });
const errorText = (e: unknown) => e instanceof Error ? e.message : tl('Could not complete the request. Please retry.', 'No se pudo completar. Intente de nuevo.');
type Props = { accountId: string; accountName: string; history: History[]; onSaved: () => Promise<unknown>;
  followUp?: { id: string; text: string } | null; lastOrder?: { sku: string; quantity: string | null }[] };

/** The two stock warnings the server writes in English. Any other text is shown as it came. */
function warning(text: string): string {
  const short = /^(.*): (\S+) cases potentially backordered; full request retained$/.exec(text);
  if (short) return tl(text, `${short[1]}: pueden faltar ${short[2]} cajas; el pedido se mantiene completo`);
  const unknown = /^(.*): distributor on-hand unknown; confirm availability$/.exec(text);
  return unknown ? tl(text, `${unknown[1]}: existencia desconocida; confirme la disponibilidad`) : text;
}

function SellSheet({ product, close }: { product: Product; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => { const node=dialog.current; if (!node) return; if (typeof node.showModal==='function') node.showModal(); else node.setAttribute('open',''); return () => { if (typeof node.close==='function') node.close(); }; }, []);
  return <dialog ref={dialog} className="visit-sheet" onCancel={close} aria-label={tl(`Sell sheet: ${product.name}`, `Hoja de venta: ${product.name}`)}>
    <header className="visit-sheet-head"><div><p className="text-xs text-muted">{tl('Product presentation', 'Presentación del producto')}</p><h2 className="text-xl font-semibold">{product.name}</h2></div>
      <Button kind="quiet" onClick={close} aria-label={tl('Close sell sheet', 'Cerrar hoja de venta')}><X size={20}/></Button></header>
    <div className="visit-sheet-picture">{product.image ? <img src={product.image} alt={product.name} /> :
      <div className="text-center text-muted"><ImageOff className="mx-auto mb-2" size={44}/>{tl('Product image not uploaded', 'Sin foto del producto')}</div>}</div>
    <dl className="visit-sheet-facts"><div><dt>SKU</dt><dd>{product.sku || product.id}</dd></div><div><dt>{tl('Package', 'Presentación')}</dt><dd>{product.package || tl('Not configured', 'Sin configurar')}</dd></div>
      <div><dt>{tl('Units per case', 'Unidades por caja')}</dt><dd>{product.units_per_case ?? tl('Not configured', 'Sin configurar')}</dd></div><div><dt>{tl('Customer case price', 'Precio por caja')}</dt><dd>{cash(product.case_price)}</dd></div></dl>
    <p className="text-xs text-muted">{tl('Price is subject to Sales Desk confirmation.', 'El precio está sujeto a confirmación de la oficina.')}</p>
  </dialog>;
}

function Quantity({ label, value, onChange, signed = false, disabled = false }: { label: string; value: string; onChange: (v: string) => void; signed?: boolean; disabled?: boolean }) {
  return <input type="number" min={signed ? -1000000 : 0} max={1000000} step={1} inputMode={signed ? 'text' : 'numeric'} aria-label={label}
    placeholder="—" value={value} disabled={disabled} onChange={e => onChange(e.target.value)} className="visit-quantity" />;
}

export function VisitWorkspace({ accountId, accountName, history, onSaved, followUp = null, lastOrder = [] }: Props) {
  useT();
  const root = `/api/field`;
  const key = encodeURIComponent(accountId);
  const [catalog, setCatalog] = useState<Product[] | null>(null);
  const [motion, setMotion] = useState<Motion>({});
  const [phase, setPhase] = useState<'inventory'|'order'|'review'|'sent'>('inventory');
  const [counts, setCounts] = useState<Record<string, Count>>({});
  const [orders, setOrders] = useState<Record<string, string>>({});
  const [incoming, setIncoming] = useState<Record<string, string>>({});
  const [coverage, setCoverage] = useState('14');
  const [selected, setSelected] = useState('');
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<'usual'|'all'|'entered'>('usual');
  const [notes, setNotes] = useState('');
  const [next, setNext] = useState('');
  const [closes, setCloses] = useState(false);
  const [date, setDate] = useState('');
  const [visitId, setVisitId] = useState(() => crypto.randomUUID());
  const [orderId, setOrderId] = useState(() => crypto.randomUUID());
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [failure, setFailure] = useState('');
  const [review, setReview] = useState<Review | null>(null);
  const [sheet, setSheet] = useState<Product | null>(null);
  const usual = new Set(history.map(p=>p.sku));
  const loadMotion = async () => {
    try { setMotion(await api.get<Motion>(`${root}/movement/${key}`)); }
    catch { setMotion({}); }
  };
  const loadCatalog = async () => {
    setFailure('');
    try {
      const result = await api.get<{ products: Product[] }>(`${root}/catalog/${key}`);
      setCatalog(result.products);
      setSelected(previous => previous || result.products.find(p=>usual.has(p.id))?.id || result.products[0]?.id || '');
      if (!history.length || !result.products.some(p=>usual.has(p.id))) setFilter('all');
    } catch(e) { setFailure(errorText(e)); }
  };
  useEffect(() => { void loadCatalog(); void loadMotion(); }, [accountId]);
  const products = catalog ?? [];
  const product = products.find(p=>p.id===selected);
  const prior = product ? history.find(p=>p.sku===product.id) : undefined;
  const observed = product ? motion[product.id] : undefined;
  const current = product ? total(counts[product.id] ?? blank()) : null;
  const selectedCount = product ? counts[product.id] ?? blank() : blank();
  const entered = Object.entries(counts).filter(([,c])=>[c.shelf,c.backroom,c.display].some(v=>v !== ''));
  const isCountValid = entered.every(([id,c])=>[c.shelf,c.backroom,c.display].every(v=>v === '' || integer(v))
    && (!c.verified || (!!motion[id]?.latest && total(c)!==null && integer(c.received) && integer(c.adjustment,true))));
  const isOrderValid = Object.values(orders).every(v=>v==='' || integer(v));
  const requested = products.filter(p=>integer(orders[p.id] ?? '') && Number(orders[p.id])>0)
    .map(p=>({item_id:p.id,cases:Number(orders[p.id])}));
  const changeCount = (id: string, patch: Partial<Count>) => {
    setCounts(old=>({...old,[id]:{...(old[id]??blank()),...patch}}));
  };
  const changeOrder = (id: string, value: string) => { setOrders(old=>({...old,[id]:value})); setReview(null); };
  const hasDraft = requested.length>0 && requested.length<=200;
  const filtered = products.filter(p=>{
    const matches = (p.name+' '+p.sku+' '+(p.package??'')).toLowerCase().includes(query.trim().toLowerCase());
    if (!matches) return false;
    if (phase==='review') return requested.some(l=>l.item_id===p.id);
    if (filter==='all') return true;
    if (filter==='entered') return phase==='inventory' ? entered.some(([id])=>id===p.id) : Number(orders[p.id])>0;
    return usual.has(p.id) || entered.some(([id])=>id===p.id) || Number(orders[p.id])>0;
  });
  const suggestions = (p: Product): number | null => {
    const rate = motion[p.id]?.weekly_units;
    const count = total(counts[p.id]??blank());
    const arriving = incoming[p.id]??'';
    if (rate == null || count==null || !p.units_per_case || !integer(arriving) || !integer(coverage) || Number(coverage)<1 || Number(coverage)>90) return null;
    return Math.max(0, Math.ceil((rate*Number(coverage)/7-count-Number(arriving))/p.units_per_case));
  };
  async function saveVisit(continueOrder: boolean, withoutCount = false) {
    setBusy(true); setFailure(''); setMessage('');
    try {
      await api.post(`${root}/visit/${key}`, { id: visitId, follow_up: next.trim(), follow_up_done: closes && followUp ? followUp.id : null, notes: withoutCount ? ORDER_ONLY : notes,
        counts: entered.map(([sku,c])=>({sku, shelf_units:numberOrNull(c.shelf), backroom_units:numberOrNull(c.backroom),
          display_units:numberOrNull(c.display), received_units:c.verified ? numberOrNull(c.received):null,
          adjustment_units:c.verified ? numberOrNull(c.adjustment):null,
          previous_count_id:c.verified ? motion[sku]?.latest.id??null:null, interval_verified:c.verified})) });
      setSaved(true);
      setMessage(withoutCount?tl('Order-only visit saved. No inventory counted or order sent.', 'Visita sin conteo guardada. No se contó inventario ni se envió pedido.'):tl('Inventory visit saved. No order was sent.', 'Visita guardada. No se envió ningún pedido.'));
      if (continueOrder) { setPhase('order'); setFilter(history.length?'usual':'all'); }
      await loadMotion();
      await onSaved().catch(()=>undefined);
    } catch(e) { setFailure(errorText(e)+tl(' Your counts are still here. Retry the same visit.', ' Sus conteos siguen aquí. Intente guardar la misma visita de nuevo.')); }
    finally { setBusy(false); }
  }
  async function request(send: boolean) {
    setBusy(true); setFailure('');
    try {
      const result = await api.post<Review>(`${root}/order/${key}`, {id:orderId,lines:requested,requested_date:date||null,send});
      setReview(result);
      setPhase(result.sent ? 'sent':'review'); setQuery('');
      if (result.sent) setMessage(result.email_held ? tl('Order request saved; email held for compliance review.', 'Pedido guardado; correo retenido para revisión de cumplimiento.') : result.route==='email' ? tl('Order request saved; email prepared for authorized approval. Not sent yet.', 'Pedido guardado; el correo quedó listo para aprobación. Todavía no se envía.') : result.route==='quickbooks' ? tl('Order request saved for authorized QuickBooks estimate entry. No stock reserved or invoice created.', 'Pedido guardado para entrar como estimado en QuickBooks. No se reservó inventario ni se creó factura.') : tl('Full order request sent to Sales Desk. No stock reserved or invoice created.', 'Pedido completo enviado a la oficina. No se reservó inventario ni se creó factura.'));
    } catch(e) { setFailure(errorText(e)+tl(' Your request is still here.', ' Su pedido sigue aquí.')); }
    finally { setBusy(false); }
  }
  function freshVisit() {
    setCounts({}); setOrders({}); setIncoming({}); setNotes(''); setNext(''); setCloses(false); setDate(''); setSaved(false);
    setVisitId(crypto.randomUUID()); setOrderId(crypto.randomUUID()); setPhase('inventory'); setFilter(history.length?'usual':'all'); setMessage(''); setReview(null);
  }
  const suggested = product ? suggestions(product) : null;
  // Whole cases of products still sold. A changed or partial line is left for the rep to decide.
  const repeat: Record<string, number> = {};
  let skipped = 0;
  for (const line of lastOrder) {
    const cases = Number(line.quantity);
    if (products.some(p => p.id === line.sku) && Number.isInteger(cases) && cases > 0) repeat[line.sku] = (repeat[line.sku] ?? 0) + cases;
    else skipped += 1;
  }
  const canRepeat = Object.keys(repeat).length > 0;
  const written = !!notes.trim() || !!next.trim() || closes;
  return <section className="visit-workspace" aria-label={tl('Field visit workspace', 'Visita al cliente')}>
    <header className="visit-heading">
      <div><h2 className="text-lg font-semibold">{tl('Store visit', 'Visita a la tienda')}</h2><p className="text-sm text-muted">{accountName}</p></div>
      <Pill tone={saved?'good':'info'}>{saved?(entered.length?tl('Inventory saved', 'Inventario guardado'):tl('Visit saved; no count', 'Visita guardada; sin conteo')):tl('Visit not saved', 'Visita sin guardar')}</Pill>
    </header>
    <nav className="visit-steps" aria-label={tl('Visit steps', 'Pasos de la visita')}>
      {(['inventory','order','review'] as const).map((step,i)=><button key={step} type="button" aria-current={phase===step?'step':undefined}
        disabled={busy || phase==='sent' || (step==='order'&&!saved) || (step==='review'&&!review) }
        onClick={()=>{setPhase(step);setQuery('');setFilter(step==='review'?'entered':'usual');}}>
        <span className="visit-step-num">{i===0&&saved?<Check size={14}/>:i+1}</span>{[tl('Count inventory', 'Contar'),tl('Take order', 'Pedido'),tl('Review', 'Revisar')][i]}</button>)}
    </nav>
    {failure && <p role="alert" className="visit-alert">{failure}</p>}
    {message && <p role="status" className="visit-status">{message}</p>}
    {catalog===null ? <div className="p-5">{failure?<Button onClick={()=>void loadCatalog()}>{tl('Retry catalog', 'Reintentar catálogo')}</Button>:<p role="status">{tl('Reading catalog and distributor inventory…', 'Leyendo el catálogo y el inventario…')}</p>}</div> :
    phase==='sent' ? <div className="p-5 space-y-3">
      <h3 className="text-lg font-semibold">{tl('Request received', 'Pedido recibido')}</h3>
      <p>{tl('Inventory counts are saved independently. Sales Desk will verify pricing, fulfillment and delivery.', 'Los conteos se guardan aparte. La oficina verificará precios, disponibilidad y entrega.')}</p>
      {review?.warnings.map(w=><p key={w} className="visit-warning">{warning(w)}</p>)}
      <Button onClick={freshVisit}>{tl('Start a new visit', 'Empezar otra visita')}</Button>
    </div> : <>
    {phase==='inventory' && followUp && <div className="m-3 rounded-lg bg-amber-50 p-3 text-sm text-amber-900"><b>{tl('Follow up from last time:', 'Seguimiento de la última vez:')}</b> {followUp.text}
      <label className="mt-2 flex min-h-11 items-center gap-2 font-semibold"><input type="checkbox" checked={closes} disabled={saved||busy} onChange={e=>setCloses(e.target.checked)}/>{tl('Done', 'Hecho')}</label></div>}
    {phase==='order' && canRepeat && <div className="m-3"><Button kind="primary" disabled={busy} onClick={()=>{setOrders(Object.fromEntries(Object.entries(repeat).map(([k,n])=>[k,String(n)])));setReview(null);setFilter('entered');}}>{tl('Same as last order', 'Igual al último pedido')} ({Object.values(repeat).reduce((a,b)=>a+b,0)} {tl('cases', 'cajas')})</Button>
      {skipped>0 && <p className="mt-1 text-xs text-muted">{tl(`${skipped} ${skipped===1?'line':'lines'} of the last invoice cannot be repeated: check them yourself.`, `${skipped} ${skipped===1?'línea':'líneas'} de la última factura no se pueden repetir: revíselas usted.`)}</p>}</div>}
    <div className="visit-toolbar">
      <label className="visit-search"><Search size={17}/><input aria-label={tl('Search products', 'Buscar productos')} placeholder={tl('Search by product, SKU or package', 'Buscar por producto, código o presentación')} value={query} onChange={e=>setQuery(e.target.value)}/></label>
      <div className="visit-filters" role="group" aria-label={tl('Product filters', 'Filtros de productos')}>
        {(['usual','all','entered'] as const).map((f,i)=><button key={f} type="button" aria-pressed={filter===f} onClick={()=>setFilter(f)}>{[tl('Usual products', 'Habituales'),tl('All products', 'Todos'),phase==='inventory'?tl('Counted', 'Contados'):tl('Ordered', 'Pedidos')][i]}</button>)}
      </div>
    </div>
    <div className="visit-split">
      <div className="visit-table-wrap">
        {phase==='inventory' ? <p className="visit-table-note">{tl('Count individual bottles, cans or units. Blank = not counted; enter 0 for an empty location.', 'Cuente botellas, latas o unidades. En blanco = sin contar; ponga 0 si el lugar está vacío.')}</p> :
          <p className="visit-table-note">{tl('Order full cases. Distributor on-hand is not a reservation; shortages can be requested as backorders.', 'Pida cajas completas. La existencia no es una reserva; lo que falte se puede pedir como pendiente.')}</p>}
        <div className="visit-product-list" role="list" aria-label={tl('Products', 'Productos')}>
        <div className={`visit-grid visit-grid-${phase==='inventory'?'count':'order'} visit-grid-head`} aria-hidden="true">
          <span>{tl('Product / SKU', 'Producto / código')}</span>{phase==='inventory'?<><span>{tl('Shelf', 'Estante')}</span><span>{tl('Backroom', 'Almacén')}</span><span>{tl('Display', 'Exhibición')}</span><span>{tl('Total units', 'Total de unidades')}</span></>:
          <><span>{tl('Store units', 'Unidades en tienda')}</span><span>{tl('Distributor on-hand', 'Existencia del distribuidor')}</span><span>{tl('Order cases', 'Cajas a pedir')}</span></>}
        </div>
        {filtered.map(p=>{
          const c = counts[p.id]??blank();
          const onHand = p.distributor_on_hand==null ? null:Number(p.distributor_on_hand);
          const wanted = Number(orders[p.id]||0);
          return <div role="listitem" key={p.id} className={`visit-grid visit-grid-${phase==='inventory'?'count':'order'} visit-product-row ${selected===p.id?'is-selected':''}`}>
            <button type="button" className="visit-product-name" aria-pressed={selected===p.id} onClick={()=>setSelected(p.id)}>
              <span className="visit-thumb">{p.image?<img src={p.image} alt="" loading="lazy"/>:<Package size={20} aria-hidden="true"/>}</span>
              <span><strong>{p.name}</strong><small>{[p.sku||p.id,p.package].filter(Boolean).join(' · ')}</small>{phase==='order' && p.compliance && <small className={p.compliance.status==='ok'?'text-emerald-700':'text-amber-700'}>{p.compliance.status==='ok'?tl('Recorded checks passed', 'Verificaciones registradas aprobadas'):p.compliance.status==='problem'?tl('Compliance hold', 'Retención de cumplimiento'):tl('Verify eligibility', 'Verificar elegibilidad')}</small>}</span>
            </button>
            {phase==='inventory'?<>
              <label><span className="visit-mobile-label">{tl('Shelf', 'Estante')}</span><Quantity label={tl(`Shelf units, ${p.name}`, `Unidades en estante, ${p.name}`)} value={c.shelf} disabled={saved||busy} onChange={v=>changeCount(p.id,{shelf:v})}/></label>
              <label><span className="visit-mobile-label">{tl('Backroom', 'Almacén')}</span><Quantity label={tl(`Backroom units, ${p.name}`, `Unidades en almacén, ${p.name}`)} value={c.backroom} disabled={saved||busy} onChange={v=>changeCount(p.id,{backroom:v})}/></label>
              <label><span className="visit-mobile-label">{tl('Display / cooler', 'Exhibición / nevera')}</span><Quantity label={tl(`Display units, ${p.name}`, `Unidades en exhibición, ${p.name}`)} value={c.display} disabled={saved||busy} onChange={v=>changeCount(p.id,{display:v})}/></label>
              <span className="visit-numerical"><span className="visit-mobile-label">{tl('Total units', 'Total de unidades')}</span>{total(c)??'—'}</span>
            </>:<>
              <span className="visit-numerical"><span className="visit-mobile-label">{tl('Store units', 'Unidades en tienda')}</span>{total(c)??'—'}</span>
              <span><span className="visit-mobile-label">{tl('Distributor on-hand', 'Existencia del distribuidor')}</span><Pill tone={onHand==null?'neutral':onHand===0?'warn':'good'}>{onHand??tl('Unknown', 'Desconocido')}</Pill></span>
              <div><span className="visit-mobile-label">{tl('Order cases', 'Cajas a pedir')}</span><Quantity label={tl(`Order cases, ${p.name}`, `Cajas a pedir, ${p.name}`)} value={orders[p.id]??''} disabled={busy||phase==='review'} onChange={v=>changeOrder(p.id,v)}/>
              {onHand!=null&&wanted>onHand&&<small className="visit-warning">{wanted-onHand} {tl('potential backorder', 'podrían faltar')}</small>}</div>
            </>}
          </div>;
        })}
        {!filtered.length && <p className="p-4 text-muted">{tl('No matching products. Choose All products to browse the catalog.', 'Ningún producto coincide. Elija Todos para ver el catálogo.')}</p>}
        </div>
      </div>
      {product && <aside className="visit-inspector" aria-label={tl('Selected product details', 'Detalles del producto')}>
        <button type="button" className="visit-image-button" onClick={()=>setSheet(product)} aria-label={tl(`Expand sell sheet: ${product.name}`, `Ampliar hoja de venta: ${product.name}`)}>
          {product.image?<img src={product.image} alt={product.name}/>:<div><ImageOff size={30} className="mx-auto"/><span>{tl('No image uploaded', 'Sin foto')}</span></div>}
          <span className="visit-image-action"><Camera size={15}/> {tl('View sell sheet', 'Ver hoja de venta')}</span>
        </button>
        <h3 className="font-semibold text-ink">{product.name}</h3>
        <p className="text-xs text-muted">{product.sku||product.id} · {product.package||tl('Package not configured', 'Presentación sin configurar')}</p>
        <dl className="visit-facts">
          <div><dt>{tl('Case price', 'Precio por caja')}</dt><dd>{cash(product.case_price)}</dd></div>
          <div><dt>{tl('Units / case', 'Unidades / caja')}</dt><dd>{product.units_per_case??'—'}</dd></div>
          <div><dt>{tl('Last purchase', 'Última compra')}</dt><dd>{prior?.previous??'—'}</dd></div>
          <div><dt>{tl('Last purchase date', 'Fecha de última compra')}</dt><dd>{prior?.last??'—'}</dd></div>
          <div><dt>{tl('Weekly movement', 'Venta semanal')}</dt><dd>{observed?.weekly_units!=null?tl(`${observed.weekly_units} units`, `${observed.weekly_units} unidades`):tl('Insufficient data', 'Faltan datos')}</dd></div>
          <div><dt>{tl('Days remaining', 'Días restantes')}</dt><dd>{observed?.days_remaining??'—'}</dd></div>
          <div><dt>{tl('Last full count', 'Último conteo completo')}</dt><dd>{observed?.latest.total??'—'}</dd></div>
          <div><dt>{tl('Valid intervals', 'Períodos válidos')}</dt><dd>{observed?.intervals??0}</dd></div>
        </dl>
        <p className="text-xs text-muted">{tl('Movement is estimated from full counts and verified intervening inventory changes, not invoices.', 'La venta se estima con conteos completos y cambios de inventario verificados, no con facturas.')}</p>
        {phase==='inventory'&&!saved&&product.units_per_case&&<div className="visit-detail"><h4 className="font-semibold">{tl('Count sealed cases quickly', 'Contar cajas cerradas rápido')}</h4>
          <div className="flex flex-wrap gap-2">{(['shelf','backroom','display'] as const).map(zone=><Button key={zone} disabled={busy||((Number(selectedCount[zone])||0)+(product.units_per_case??0)>1000000)}
            onClick={()=>changeCount(product.id,{[zone]:String((Number(selectedCount[zone])||0)+(product.units_per_case??0))})}>{tl(`+1 case to ${zone}`, `+1 caja en ${{ shelf: 'estante', backroom: 'almacén', display: 'exhibición' }[zone]}`)}</Button>)}</div>
          <p className="text-xs text-muted">{tl(`Adds ${product.units_per_case} units per case to the count.`, `Suma ${product.units_per_case} unidades por caja al conteo.`)}</p></div>}
        {phase==='inventory' && !saved && observed?.latest && <div className="visit-detail">
          <h4 className="font-semibold">{tl('Changes since previous full count', 'Cambios desde el último conteo completo')}</h4>
          <p className="text-xs text-muted">{tl(`Previous count: ${new Date(observed.latest.at).toLocaleString()}. Enter 0 if verified none.`, `Conteo anterior: ${new Date(observed.latest.at).toLocaleString('es-419')}. Ponga 0 si verificó que no hubo.`)}</p>
          <label>{tl('Confirmed receipts (units)', 'Recibido confirmado (unidades)')}<Quantity label={tl('Confirmed receipts', 'Recibido confirmado')} value={selectedCount.received} disabled={busy} onChange={v=>changeCount(product.id,{received:v,verified:false})}/></label>
          <label>{tl('Net non-sale adjustment (+ in / − out)', 'Ajuste que no es venta (+ entra / − sale)')}<Quantity label={tl('Net non-sale adjustment', 'Ajuste que no es venta')} value={selectedCount.adjustment} signed disabled={busy} onChange={v=>changeCount(product.id,{adjustment:v,verified:false})}/></label>
          <label className="visit-checkbox"><input type="checkbox" checked={selectedCount.verified} disabled={busy||total(selectedCount)===null||!integer(selectedCount.received)||!integer(selectedCount.adjustment,true)}
            onChange={e=>changeCount(product.id,{verified:e.target.checked})}/>{tl('I verified all receipts and non-sale stock changes since that count.', 'Verifiqué todo lo recibido y los cambios que no son ventas desde ese conteo.')}</label>
        </div>}
        {phase==='order' && <div className="visit-detail">
          <h4 className="font-semibold">{tl('Suggested replenishment', 'Reposición sugerida')}</h4>
          <label>{tl('Target coverage (days)', 'Días que debe cubrir')}<Quantity label={tl('Target coverage days', 'Días que debe cubrir')} value={coverage} onChange={setCoverage}/></label>
          <label>{tl('Confirmed incoming units', 'Unidades por llegar confirmadas')}<Quantity label={tl('Confirmed incoming units', 'Unidades por llegar confirmadas')} value={incoming[product.id]??''} onChange={v=>setIncoming(old=>({...old,[product.id]:v}))}/></label>
          {suggested==null?<p className="text-xs text-muted">{tl('Requires a full count, at least two valid intervals, configured case pack, and confirmed incoming quantity.', 'Necesita un conteo completo, al menos dos períodos válidos, unidades por caja y la cantidad por llegar.')}</p>:<><p className="font-semibold">{tl(`${suggested} cases suggested`, `${suggested} cajas sugeridas`)}</p>
          <Button onClick={()=>changeOrder(product.id,String(suggested))}>{tl('Use suggestion', 'Usar sugerencia')}</Button></>}
        </div>}
      </aside>}
    </div>
    {phase==='inventory' && <footer className="visit-footer">
      <div className="flex-1"><label className="block text-xs font-medium text-muted mb-1" htmlFor="visit-notes">{tl('Visit notes', 'Notas de la visita')}</label>
        <textarea id="visit-notes" placeholder={tl('Visit notes and next steps', 'Notas de la visita y próximos pasos')} maxLength={4000} value={notes} disabled={saved||busy} onChange={e=>setNotes(e.target.value)} rows={2} className="w-full rounded-md border p-2"/>
        <label className="mt-2 mb-1 block text-xs font-medium text-muted" htmlFor="visit-next">{tl('Follow up next time (shown when you plan your day)', 'Seguimiento para la próxima vez (aparece cuando planea su día)')}</label>
        <input id="visit-next" maxLength={500} value={next} disabled={saved||busy} onChange={e=>setNext(e.target.value)} placeholder={tl('Example: bring samples for the tasting', 'Ejemplo: llevar muestras para la degustación')} className="w-full rounded-md border p-2"/>
        <p className="text-xs text-muted">{tl(`${entered.length} products counted. Partial counts are retained but not used as complete inventory.`, `${entered.length} productos contados. Los conteos parciales se guardan, pero no cuentan como inventario completo.`)}</p></div>
      {saved?<div className="visit-footer-actions"><Button onClick={freshVisit}>{tl('Start another visit', 'Empezar otra visita')}</Button><Button kind="primary" onClick={()=>setPhase('order')}>{tl('Continue to order', 'Seguir al pedido')} <ArrowRight size={17}/></Button></div>:<div className="visit-footer-actions">
        <Button disabled={busy||!isCountValid||(!entered.length&&!written)} onClick={()=>void saveVisit(false)}>{tl('Save visit only', 'Guardar solo la visita')}</Button>
        <Button kind="primary" disabled={busy||!isCountValid||(!entered.length&&!written)} onClick={()=>void saveVisit(true)}>{tl('Save & take order', 'Guardar y tomar pedido')} <ArrowRight size={17}/></Button>
        <Button kind="quiet" disabled={busy||entered.length>0||written} onClick={()=>void saveVisit(true,true)}>{tl('Order without count', 'Pedir sin contar')}</Button>
      </div>}
    </footer>}
    {phase==='order' && <footer className="visit-footer">
      <label className="text-sm">{tl('Requested delivery (optional)', 'Entrega deseada (opcional)')}<input type="date" className="block rounded-md border p-2" value={date} disabled={busy} onChange={e=>{setDate(e.target.value);setReview(null);}}/></label>
      <div className="ml-auto"><p className="text-sm font-semibold">{tl(`${requested.reduce((s,l)=>s+l.cases,0)} cases requested · ${requested.length} products`, `${requested.reduce((s,l)=>s+l.cases,0)} cajas pedidas · ${requested.length} productos`)}</p><p className="text-xs text-muted">{requested.length>200?tl('Limit each request to 200 products.', 'Máximo 200 productos por pedido.'):tl('Prices and stock will be checked on review.', 'Los precios y la existencia se revisan en el siguiente paso.')}</p></div>
      <Button kind="primary" disabled={busy||!isOrderValid||!hasDraft} onClick={()=>void request(false)}>{tl('Review order', 'Revisar pedido')} <ArrowRight size={17}/></Button>
    </footer>}
    {phase==='review' && review && <div className="visit-review">
      <h3 className="font-semibold">{tl('Confirm full request', 'Confirmar pedido completo')}</h3>
      <Pill tone="info">{review.email_held?tl('Email held — compliance review', 'Correo retenido — revisión de cumplimiento'):review.route==='email'?tl('Email (approval required)', 'Correo (requiere aprobación)'):review.route==='quickbooks'?tl('QuickBooks (review required)', 'QuickBooks (requiere revisión)'):tl('Sales Desk review', 'Revisión de la oficina')}</Pill>
      <p className="text-sm text-muted">{tl('The Sales Desk will review the order, including any unfilled demand. Prices are indicative until verified.', 'La oficina revisará el pedido, incluido lo que falte. Los precios son indicativos hasta verificarse.')}</p>
      {review.match.lines.filter(l=>!l.removed).map(l=><div key={l.n} className="visit-review-line"><span>{l.item_name} · {l.qty} {tl('cases', 'cajas')}</span><strong>{cash(l.amount)}</strong></div>)}
      <div className="visit-review-line"><strong>{tl('Estimated total', 'Total estimado')}</strong><strong>{review.match.lines.some(l=>!l.removed && l.amount==null)?tl('Incomplete', 'Incompleto'):cash(review.match.total)}</strong></div>
      {[...review.warnings,...review.match.problems].map((w,i)=><p key={i} className="visit-warning">{warning(w)}</p>)}
      <div className="flex flex-wrap justify-end gap-2"><Button disabled={busy} onClick={()=>setPhase('order')}><ArrowLeft size={16}/>{tl('Edit order', 'Editar pedido')}</Button>
        <Button kind="primary" disabled={busy} onClick={()=>void request(true)}>{tl('Send full request', 'Enviar pedido completo')}</Button></div>
    </div>}
    </>}
    {sheet&&<SellSheet product={sheet} close={()=>setSheet(null)}/>}
  </section>;
}
