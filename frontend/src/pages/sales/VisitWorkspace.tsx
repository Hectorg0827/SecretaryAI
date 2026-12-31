import { useEffect, useRef, useState } from 'react';
import { ArrowLeft, ArrowRight, Camera, Check, ImageOff, Package, Search, X } from 'lucide-react';
import { api } from '../../lib/api';
import type { OrderMatch } from '../../lib/salesOps';
import { Button, Pill } from './fieldUi';
import './visit-workspace.css';

type Product = { id: string; sku: string; name: string; package?: string | null; image?: string | null;
  units_per_case?: number | null; case_price: string | number | null; distributor_on_hand: string | number | null };
type History = { sku: string; name: string; previous: number | null; last: string; ytd: number | null; invoice: string };
type Snapshot = { latest: { id: string; at: string; total: number }; intervals: number; weekly_units: number | null; days_remaining: number | null };
type Motion = Record<string, Snapshot>;
type Count = { shelf: string; backroom: string; display: string; received: string; adjustment: string; verified: boolean };
type Stock = { item_id: string; requested_cases: number; on_hand: string | null; potential_backorder: string | null };
type Review = { sent: boolean; duplicate?: boolean; match: OrderMatch; stock: Stock[]; warnings: string[]; route?: "queue"|"email"|"quickbooks" };
const blank = (): Count => ({ shelf: '', backroom: '', display: '', received: '', adjustment: '', verified: false });
const integer = (v: string, signed = false) => v.trim() !== '' && Number.isInteger(Number(v)) && Number(v) >= (signed ? -1000000 : 0) && Number(v) <= 1000000;
const numberOrNull = (v: string) => v.trim() === '' ? null : Number(v);
const total = (c: Count) => [c.shelf, c.backroom, c.display].every(v => integer(v)) ? Number(c.shelf)+Number(c.backroom)+Number(c.display) : null;
const cash = (v: string | number | null | undefined) => v == null ? '—' : Number(v).toLocaleString('en-US', { style: 'currency', currency: 'USD' });
const errorText = (e: unknown) => e instanceof Error ? e.message : 'Could not complete the request. Please retry.';
type Props = { accountId: string; accountName: string; history: History[]; onSaved: () => Promise<unknown>;
  followUp?: { id: string; text: string } | null; lastOrder?: { sku: string; quantity: string | null }[] };

function SellSheet({ product, close }: { product: Product; close: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => { const node=dialog.current; if (!node) return; if (typeof node.showModal==='function') node.showModal(); else node.setAttribute('open',''); return () => { if (typeof node.close==='function') node.close(); }; }, []);
  return <dialog ref={dialog} className="visit-sheet" onCancel={close} aria-label={`Sell sheet: ${product.name}`}>
    <header className="visit-sheet-head"><div><p className="text-xs text-muted">Product presentation</p><h2 className="text-xl font-semibold">{product.name}</h2></div>
      <Button kind="quiet" onClick={close} aria-label="Close sell sheet"><X size={20}/></Button></header>
    <div className="visit-sheet-picture">{product.image ? <img src={product.image} alt={product.name} /> :
      <div className="text-center text-muted"><ImageOff className="mx-auto mb-2" size={44}/>Product image not uploaded</div>}</div>
    <dl className="visit-sheet-facts"><div><dt>SKU</dt><dd>{product.sku || product.id}</dd></div><div><dt>Package</dt><dd>{product.package || 'Not configured'}</dd></div>
      <div><dt>Units per case</dt><dd>{product.units_per_case ?? 'Not configured'}</dd></div><div><dt>Customer case price</dt><dd>{cash(product.case_price)}</dd></div></dl>
    <p className="text-xs text-muted">Price is subject to Sales Desk confirmation.</p>
  </dialog>;
}

function Quantity({ label, value, onChange, signed = false, disabled = false }: { label: string; value: string; onChange: (v: string) => void; signed?: boolean; disabled?: boolean }) {
  return <input type="number" min={signed ? -1000000 : 0} max={1000000} step={1} inputMode={signed ? 'text' : 'numeric'} aria-label={label}
    placeholder="—" value={value} disabled={disabled} onChange={e => onChange(e.target.value)} className="visit-quantity" />;
}

export function VisitWorkspace({ accountId, accountName, history, onSaved, followUp = null, lastOrder = [] }: Props) {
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
      await api.post(`${root}/visit/${key}`, { id: visitId, follow_up: next.trim(), follow_up_done: closes && followUp ? followUp.id : null, notes: withoutCount ? "Order-only visit; no inventory counted." : notes,
        counts: entered.map(([sku,c])=>({sku, shelf_units:numberOrNull(c.shelf), backroom_units:numberOrNull(c.backroom),
          display_units:numberOrNull(c.display), received_units:c.verified ? numberOrNull(c.received):null,
          adjustment_units:c.verified ? numberOrNull(c.adjustment):null,
          previous_count_id:c.verified ? motion[sku]?.latest.id??null:null, interval_verified:c.verified})) });
      setSaved(true);
      setMessage(withoutCount?"Order-only visit saved. No inventory counted or order sent.":"Inventory visit saved. No order was sent.");
      if (continueOrder) { setPhase('order'); setFilter(history.length?'usual':'all'); }
      await loadMotion();
      await onSaved().catch(()=>undefined);
    } catch(e) { setFailure(errorText(e)+' Your counts are still here. Retry the same visit.'); }
    finally { setBusy(false); }
  }
  async function request(send: boolean) {
    setBusy(true); setFailure('');
    try {
      const result = await api.post<Review>(`${root}/order/${key}`, {id:orderId,lines:requested,requested_date:date||null,send});
      setReview(result);
      setPhase(result.sent ? 'sent':'review'); setQuery('');
      if (result.sent) setMessage(result.route==='email' ? 'Order request saved; email prepared for authorized approval. Not sent yet.' : result.route==='quickbooks' ? 'Order request saved for authorized QuickBooks estimate entry. No stock reserved or invoice created.' : 'Full order request sent to Sales Desk. No stock reserved or invoice created.');
    } catch(e) { setFailure(errorText(e)+' Your request is still here.'); }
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
  return <section className="visit-workspace" aria-label="Field visit workspace">
    <header className="visit-heading">
      <div><h2 className="text-lg font-semibold">Store visit</h2><p className="text-sm text-muted">{accountName}</p></div>
      <Pill tone={saved?'good':'info'}>{saved?(entered.length?'Inventory saved':'Visit saved; no count'):'Visit not saved'}</Pill>
    </header>
    <nav className="visit-steps" aria-label="Visit steps">
      {(['inventory','order','review'] as const).map((step,i)=><button key={step} type="button" aria-current={phase===step?'step':undefined}
        disabled={busy || phase==='sent' || (step==='order'&&!saved) || (step==='review'&&!review) }
        onClick={()=>{setPhase(step);setQuery('');setFilter(step==='review'?'entered':'usual');}}>
        <span className="visit-step-num">{i===0&&saved?<Check size={14}/>:i+1}</span>{['Count inventory','Take order','Review'][i]}</button>)}
    </nav>
    {failure && <p role="alert" className="visit-alert">{failure}</p>}
    {message && <p role="status" className="visit-status">{message}</p>}
    {catalog===null ? <div className="p-5">{failure?<Button onClick={()=>void loadCatalog()}>Retry catalog</Button>:<p role="status">Reading catalog and distributor inventory…</p>}</div> :
    phase==='sent' ? <div className="p-5 space-y-3">
      <h3 className="text-lg font-semibold">Request received</h3>
      <p>Inventory counts are saved independently. Sales Desk will verify pricing, fulfillment and delivery.</p>
      {review?.warnings.map(w=><p key={w} className="visit-warning">{w}</p>)}
      <Button onClick={freshVisit}>Start a new visit</Button>
    </div> : <>
    {phase==='inventory' && followUp && <div className="m-3 rounded-lg bg-amber-50 p-3 text-sm text-amber-900"><b>Follow up from last time:</b> {followUp.text}
      <label className="mt-2 flex min-h-11 items-center gap-2 font-semibold"><input type="checkbox" checked={closes} disabled={saved||busy} onChange={e=>setCloses(e.target.checked)}/>Done</label></div>}
    {phase==='order' && canRepeat && <div className="m-3"><Button kind="primary" disabled={busy} onClick={()=>{setOrders(Object.fromEntries(Object.entries(repeat).map(([k,n])=>[k,String(n)])));setReview(null);setFilter('entered');}}>Same as last order ({Object.values(repeat).reduce((a,b)=>a+b,0)} cases)</Button>
      {skipped>0 && <p className="mt-1 text-xs text-muted">{skipped} {skipped===1?'line':'lines'} of the last invoice cannot be repeated: check them yourself.</p>}</div>}
    <div className="visit-toolbar">
      <label className="visit-search"><Search size={17}/><input aria-label="Search products" placeholder="Search by product, SKU or package" value={query} onChange={e=>setQuery(e.target.value)}/></label>
      <div className="visit-filters" role="group" aria-label="Product filters">
        {(['usual','all','entered'] as const).map((f,i)=><button key={f} type="button" aria-pressed={filter===f} onClick={()=>setFilter(f)}>{['Usual products','All products',phase==='inventory'?'Counted':'Ordered'][i]}</button>)}
      </div>
    </div>
    <div className="visit-split">
      <div className="visit-table-wrap">
        {phase==='inventory' ? <p className="visit-table-note">Count individual bottles, cans or units. Blank = not counted; enter 0 for an empty location.</p> :
          <p className="visit-table-note">Order full cases. Distributor on-hand is not a reservation; shortages can be requested as backorders.</p>}
        <div className="visit-product-list" role="list" aria-label="Products">
        <div className={`visit-grid visit-grid-${phase==='inventory'?'count':'order'} visit-grid-head`} aria-hidden="true">
          <span>Product / SKU</span>{phase==='inventory'?<><span>Shelf</span><span>Backroom</span><span>Display</span><span>Total units</span></>:
          <><span>Store units</span><span>Distributor on-hand</span><span>Order cases</span></>}
        </div>
        {filtered.map(p=>{
          const c = counts[p.id]??blank();
          const onHand = p.distributor_on_hand==null ? null:Number(p.distributor_on_hand);
          const wanted = Number(orders[p.id]||0);
          return <div role="listitem" key={p.id} className={`visit-grid visit-grid-${phase==='inventory'?'count':'order'} visit-product-row ${selected===p.id?'is-selected':''}`}>
            <button type="button" className="visit-product-name" aria-pressed={selected===p.id} onClick={()=>setSelected(p.id)}>
              <span className="visit-thumb">{p.image?<img src={p.image} alt="" loading="lazy"/>:<Package size={20} aria-hidden="true"/>}</span>
              <span><strong>{p.name}</strong><small>{[p.sku||p.id,p.package].filter(Boolean).join(' · ')}</small></span>
            </button>
            {phase==='inventory'?<>
              <label><span className="visit-mobile-label">Shelf</span><Quantity label={`Shelf units, ${p.name}`} value={c.shelf} disabled={saved||busy} onChange={v=>changeCount(p.id,{shelf:v})}/></label>
              <label><span className="visit-mobile-label">Backroom</span><Quantity label={`Backroom units, ${p.name}`} value={c.backroom} disabled={saved||busy} onChange={v=>changeCount(p.id,{backroom:v})}/></label>
              <label><span className="visit-mobile-label">Display / cooler</span><Quantity label={`Display units, ${p.name}`} value={c.display} disabled={saved||busy} onChange={v=>changeCount(p.id,{display:v})}/></label>
              <span className="visit-numerical"><span className="visit-mobile-label">Total units</span>{total(c)??'—'}</span>
            </>:<>
              <span className="visit-numerical"><span className="visit-mobile-label">Store units</span>{total(c)??'—'}</span>
              <span><span className="visit-mobile-label">Distributor on-hand</span><Pill tone={onHand==null?'neutral':onHand===0?'warn':'good'}>{onHand??'Unknown'}</Pill></span>
              <div><span className="visit-mobile-label">Order cases</span><Quantity label={`Order cases, ${p.name}`} value={orders[p.id]??''} disabled={busy||phase==='review'} onChange={v=>changeOrder(p.id,v)}/>
              {onHand!=null&&wanted>onHand&&<small className="visit-warning">{wanted-onHand} potential backorder</small>}</div>
            </>}
          </div>;
        })}
        {!filtered.length && <p className="p-4 text-muted">No matching products. Choose All products to browse the catalog.</p>}
        </div>
      </div>
      {product && <aside className="visit-inspector" aria-label="Selected product details">
        <button type="button" className="visit-image-button" onClick={()=>setSheet(product)} aria-label={`Expand sell sheet: ${product.name}`}>
          {product.image?<img src={product.image} alt={product.name}/>:<div><ImageOff size={30} className="mx-auto"/><span>No image uploaded</span></div>}
          <span className="visit-image-action"><Camera size={15}/> View sell sheet</span>
        </button>
        <h3 className="font-semibold text-ink">{product.name}</h3>
        <p className="text-xs text-muted">{product.sku||product.id} · {product.package||'Package not configured'}</p>
        <dl className="visit-facts">
          <div><dt>Case price</dt><dd>{cash(product.case_price)}</dd></div>
          <div><dt>Units / case</dt><dd>{product.units_per_case??'—'}</dd></div>
          <div><dt>Last purchase</dt><dd>{prior?.previous??'—'}</dd></div>
          <div><dt>Last purchase date</dt><dd>{prior?.last??'—'}</dd></div>
          <div><dt>Weekly movement</dt><dd>{observed?.weekly_units!=null?`${observed.weekly_units} units`:'Insufficient data'}</dd></div>
          <div><dt>Days remaining</dt><dd>{observed?.days_remaining??'—'}</dd></div>
          <div><dt>Last full count</dt><dd>{observed?.latest.total??'—'}</dd></div>
          <div><dt>Valid intervals</dt><dd>{observed?.intervals??0}</dd></div>
        </dl>
        <p className="text-xs text-muted">Movement is estimated from full counts and verified intervening inventory changes, not invoices.</p>
        {phase==='inventory'&&!saved&&product.units_per_case&&<div className="visit-detail"><h4 className="font-semibold">Count sealed cases quickly</h4>
          <div className="flex flex-wrap gap-2">{(['shelf','backroom','display'] as const).map(zone=><Button key={zone} disabled={busy||((Number(selectedCount[zone])||0)+(product.units_per_case??0)>1000000)}
            onClick={()=>changeCount(product.id,{[zone]:String((Number(selectedCount[zone])||0)+(product.units_per_case??0))})}>+1 case to {zone}</Button>)}</div>
          <p className="text-xs text-muted">Adds {product.units_per_case} units per case to the count.</p></div>}
        {phase==='inventory' && !saved && observed?.latest && <div className="visit-detail">
          <h4 className="font-semibold">Changes since previous full count</h4>
          <p className="text-xs text-muted">Previous count: {new Date(observed.latest.at).toLocaleString()}. Enter 0 if verified none.</p>
          <label>Confirmed receipts (units)<Quantity label="Confirmed receipts" value={selectedCount.received} disabled={busy} onChange={v=>changeCount(product.id,{received:v,verified:false})}/></label>
          <label>Net non-sale adjustment (+ in / − out)<Quantity label="Net non-sale adjustment" value={selectedCount.adjustment} signed disabled={busy} onChange={v=>changeCount(product.id,{adjustment:v,verified:false})}/></label>
          <label className="visit-checkbox"><input type="checkbox" checked={selectedCount.verified} disabled={busy||total(selectedCount)===null||!integer(selectedCount.received)||!integer(selectedCount.adjustment,true)}
            onChange={e=>changeCount(product.id,{verified:e.target.checked})}/>I verified all receipts and non-sale stock changes since that count.</label>
        </div>}
        {phase==='order' && <div className="visit-detail">
          <h4 className="font-semibold">Suggested replenishment</h4>
          <label>Target coverage (days)<Quantity label="Target coverage days" value={coverage} onChange={setCoverage}/></label>
          <label>Confirmed incoming units<Quantity label="Confirmed incoming units" value={incoming[product.id]??''} onChange={v=>setIncoming(old=>({...old,[product.id]:v}))}/></label>
          {suggested==null?<p className="text-xs text-muted">Requires a full count, at least two valid intervals, configured case pack, and confirmed incoming quantity.</p>:<><p className="font-semibold">{suggested} cases suggested</p>
          <Button onClick={()=>changeOrder(product.id,String(suggested))}>Use suggestion</Button></>}
        </div>}
      </aside>}
    </div>
    {phase==='inventory' && <footer className="visit-footer">
      <div className="flex-1"><label className="block text-xs font-medium text-muted mb-1" htmlFor="visit-notes">Visit notes</label>
        <textarea id="visit-notes" placeholder="Visit notes and next steps" maxLength={4000} value={notes} disabled={saved||busy} onChange={e=>setNotes(e.target.value)} rows={2} className="w-full rounded-md border p-2"/>
        <label className="mt-2 mb-1 block text-xs font-medium text-muted" htmlFor="visit-next">Follow up next time (shown when you plan your day)</label>
        <input id="visit-next" maxLength={500} value={next} disabled={saved||busy} onChange={e=>setNext(e.target.value)} placeholder="Example: bring samples for the tasting" className="w-full rounded-md border p-2"/>
        <p className="text-xs text-muted">{entered.length} products counted. Partial counts are retained but not used as complete inventory.</p></div>
      {saved?<div className="visit-footer-actions"><Button onClick={freshVisit}>Start another visit</Button><Button kind="primary" onClick={()=>setPhase('order')}>Continue to order <ArrowRight size={17}/></Button></div>:<div className="visit-footer-actions">
        <Button disabled={busy||!isCountValid||(!entered.length&&!written)} onClick={()=>void saveVisit(false)}>Save visit only</Button>
        <Button kind="primary" disabled={busy||!isCountValid||(!entered.length&&!written)} onClick={()=>void saveVisit(true)}>Save & take order <ArrowRight size={17}/></Button>
        <Button kind="quiet" disabled={busy||entered.length>0||written} onClick={()=>void saveVisit(true,true)}>Order without count</Button>
      </div>}
    </footer>}
    {phase==='order' && <footer className="visit-footer">
      <label className="text-sm">Requested delivery (optional)<input type="date" className="block rounded-md border p-2" value={date} disabled={busy} onChange={e=>{setDate(e.target.value);setReview(null);}}/></label>
      <div className="ml-auto"><p className="text-sm font-semibold">{requested.reduce((s,l)=>s+l.cases,0)} cases requested · {requested.length} products</p><p className="text-xs text-muted">{requested.length>200?'Limit each request to 200 products.':'Prices and stock will be checked on review.'}</p></div>
      <Button kind="primary" disabled={busy||!isOrderValid||!hasDraft} onClick={()=>void request(false)}>Review order <ArrowRight size={17}/></Button>
    </footer>}
    {phase==='review' && review && <div className="visit-review">
      <h3 className="font-semibold">Confirm full request</h3>
      <Pill tone="info">{review.route==='email'?'Email (approval required)':review.route==='quickbooks'?'QuickBooks (review required)':'Sales Desk review'}</Pill>
      <p className="text-sm text-muted">The Sales Desk will review the order, including any unfilled demand. Prices are indicative until verified.</p>
      {review.match.lines.filter(l=>!l.removed).map(l=><div key={l.n} className="visit-review-line"><span>{l.item_name} · {l.qty} cases</span><strong>{cash(l.amount)}</strong></div>)}
      <div className="visit-review-line"><strong>Estimated total</strong><strong>{review.match.lines.some(l=>!l.removed && l.amount==null)?'Incomplete':cash(review.match.total)}</strong></div>
      {[...review.warnings,...review.match.problems].map((w,i)=><p key={i} className="visit-warning">{w}</p>)}
      <div className="flex flex-wrap justify-end gap-2"><Button disabled={busy} onClick={()=>setPhase('order')}><ArrowLeft size={16}/>Edit order</Button>
        <Button kind="primary" disabled={busy} onClick={()=>void request(true)}>Send full request</Button></div>
    </div>}
    </>}
    {sheet&&<SellSheet product={sheet} close={()=>setSheet(null)}/>}
  </section>;
}
