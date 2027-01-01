/** Plan my day: pick stops, add who is close, then prepare each visit. */
import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowLeft, Check, Plus, Share2, X } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { ConnectQuickBooks } from '../components/ui/ConnectQuickBooks';
import { api } from '../lib/api';
import { dayPlan, miles, orderRoute, pickBest, suggest, type PlanAccount, type PlanProspect, type SavedStop } from '../lib/dayPlan';
import { formatCurrency, formatDate, tl, useT, type Lang } from '../lib/i18n';
import { isQuickBooksNotConnected } from '../lib/quickbooks';

const MAIN = 'flex min-h-13 w-full items-center justify-center gap-2 rounded-xl bg-accent px-4 text-base font-bold text-white hover:bg-accent-strong disabled:bg-slate-200 disabled:text-slate-600';
const SIDE = 'flex min-h-11 flex-1 items-center justify-center gap-2 rounded-xl border border-line-strong bg-white px-3 text-sm font-semibold text-ink hover:bg-hover';
const CARD = 'rounded-2xl border border-line bg-white p-4';

/** The one reason worth showing, the most urgent first. */
export function reason(a: PlanAccount, lang: Lang): { text: string; bad: boolean } | null {
  const cash = (v: string) => formatCurrency(lang, Number(v));
  if (a.past_due) return { bad: true, text: tl(`Owes ${cash(a.past_due.amount)}, ${a.past_due.days} days late`, `Debe ${cash(a.past_due.amount)}, ${a.past_due.days} días tarde`) };
  if (a.late) return { bad: false, text: tl(`Last order ${a.late.days_since} days ago, usually every ${a.late.usual_days}`, `Último pedido hace ${a.late.days_since} días, normalmente cada ${a.late.usual_days}`) };
  if (a.due_soon) return { bad: false, text: a.due_soon.days === 0 ? tl(`${cash(a.due_soon.amount)} is due today`, `${cash(a.due_soon.amount)} vence hoy`)
    : tl(`${cash(a.due_soon.amount)} is due in ${a.due_soon.days} days`, `${cash(a.due_soon.amount)} vence en ${a.due_soon.days} días`) };
  if (a.follow_up) return { bad: false, text: tl('Has something to follow up', 'Tiene un seguimiento pendiente') };
  return null;
}

/** Where the stops are compared with each other. Not a street map: no street is drawn. */
function Spots({ accounts, route }: { accounts: PlanAccount[]; route: PlanAccount[] }) {
  const shown = accounts.filter((a) => a.point);
  if (shown.length < 2) return null;
  const lats = shown.map((a) => a.point![0]), lons = shown.map((a) => a.point![1]);
  const mid = Math.cos((((Math.min(...lats) + Math.max(...lats)) / 2) * Math.PI) / 180);
  const wide = Math.max((Math.max(...lons) - Math.min(...lons)) * mid, 1e-4), tall = Math.max(Math.max(...lats) - Math.min(...lats), 1e-4);
  const k = Math.min(300 / wide, 130 / tall);
  const at = (a: PlanAccount): [number, number] => [180 + (a.point![1] - (Math.min(...lons) + Math.max(...lons)) / 2) * mid * k, 85 - (a.point![0] - (Math.min(...lats) + Math.max(...lats)) / 2) * k];
  const stops = route.map((a, i) => ({ a, n: i + 1 })).filter((s) => s.a.point);
  return <svg viewBox="0 0 360 170" aria-hidden="true" className="w-full rounded-2xl bg-[#e6ecf5]">
    <path d="M0 40H360M0 85H360M0 130H360M60 0V170M140 0V170M220 0V170M300 0V170" stroke="#fff" strokeWidth="5" />
    {stops.length > 1 && <polyline points={stops.map((s) => at(s.a).join(',')).join(' ')} fill="none" stroke="#2457e6" strokeWidth="4" strokeLinejoin="round" />}
    {shown.filter((a) => !route.includes(a)).map((a) => <circle key={a.id} cx={at(a)[0]} cy={at(a)[1]} r="5" fill="#667085" stroke="#fff" strokeWidth="2" />)}
    {stops.map((s) => <g key={s.a.id}><circle cx={at(s.a)[0]} cy={at(s.a)[1]} r="12" fill="#2457e6" stroke="#fff" strokeWidth="2" />
      <text x={at(s.a)[0]} y={at(s.a)[1] + 4.5} textAnchor="middle" fontSize="13" fontWeight="700" fill="#fff">{s.n}</text></g>)}
  </svg>;
}

type SheetProduct = { id: string; name: string; package?: string | null; image?: string | null; units_per_case?: number | null; case_price: string | number | null };

function SellSheet({ account, item, close }: { account: PlanAccount; item: { item_id: string; name: string }; close: () => void }) {
  const { lang } = useT();
  const [product, setProduct] = useState<SheetProduct | null | undefined>();
  const [note, setNote] = useState('');
  useEffect(() => {
    let active = true;
    api.get<{ products: SheetProduct[] }>(`/api/field/catalog/${encodeURIComponent(account.id)}`)
      .then((r) => { if (active) setProduct(r.products.find((p) => p.id === item.item_id) ?? null); }).catch(() => { if (active) setProduct(null); });
    return () => { active = false; };
  }, [account.id, item.item_id]);
  // No price in the message: the office confirms prices first.
  const text = [tl(`For ${account.name}`, `Para ${account.name}`), item.name, product?.package, product?.units_per_case ? tl(`${product.units_per_case} per case`, `${product.units_per_case} por caja`) : '',
    tl('Ask me about adding it to your next order.', 'Pregúnteme cómo agregarlo a su próximo pedido.')].filter(Boolean).join('\n');
  const share = async () => {
    try {
      if (navigator.share) { await navigator.share({ title: item.name, text }); return; }
      await navigator.clipboard.writeText(text);
      setNote(tl('Copied. Paste it into your message.', 'Copiado. Péguelo en su mensaje.'));
    } catch (e) { if ((e as Error)?.name !== 'AbortError') setNote(tl('Could not share it from this device.', 'No se pudo compartir desde este dispositivo.')); }
  };
  return <div role="dialog" aria-modal="true" aria-label={tl(`Sell sheet: ${item.name}`, `Hoja de venta: ${item.name}`)} className="fixed inset-0 z-50 flex flex-col bg-white">
    <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto bg-[#fff6e0] p-6 text-ink">
      <p className="font-semibold">{tl(`Made for ${account.name}`, `Hecho para ${account.name}`)}</p>
      <h2 className="text-4xl font-bold leading-none tracking-tight">{item.name}</h2>
      {product?.image ? <img src={product.image} alt={item.name} className="mx-auto max-h-[45vh] min-h-0 object-contain" />
        : <p className="mx-auto flex h-48 w-full max-w-xs items-center justify-center rounded-2xl border border-dashed border-slate-400 text-center text-sm text-muted">{product === undefined ? tl('Reading product…', 'Leyendo producto…') : tl('No photo yet. The owner can add one.', 'Aún sin foto. El dueño puede agregarla.')}</p>}
      <p className="text-xl font-semibold">{[product?.package, product?.units_per_case && tl(`${product.units_per_case} per case`, `${product.units_per_case} por caja`), product?.case_price != null && formatCurrency(lang, Number(product.case_price))].filter(Boolean).join(' · ')}</p>
      {product?.case_price != null && <p className="text-sm">{tl('Price per case, to be confirmed by the office.', 'Precio por caja, sujeto a confirmación de la oficina.')}</p>}
      {note && <p role="status" className="text-sm font-semibold">{note}</p>}
    </div>
    <div className="flex gap-3 border-t border-line p-4"><button type="button" autoFocus className={SIDE} onClick={close}>{tl('Close', 'Cerrar')}</button>
      <button type="button" className={`${MAIN} flex-1`} onClick={() => void share()}><Share2 size={18} aria-hidden="true" />{tl('Share', 'Compartir')}</button></div>
  </div>;
}

export function PlanDay() {
  const { lang } = useT();
  const navigate = useNavigate();
  const [accounts, setAccounts] = useState<PlanAccount[] | null>(null);
  const [state, setState] = useState<'loading' | 'ready' | 'error' | 'no_quickbooks'>('loading');
  const [round, reload] = useState(0);
  const [ids, setIds] = useState<string[]>([]);
  const [discovery, setDiscovery] = useState(false);
  const [lead, setLead] = useState<PlanProspect | null>(null);
  const [leadIn, setLeadIn] = useState(false);
  const [kept, setKept] = useState<SavedStop[]>([]); // leads already in a saved plan
  const [done, setDone] = useState<string[]>([]);
  const [all, setAll] = useState(false);
  const [query, setQuery] = useState('');
  const [at, setAt] = useState<number | null>(null); // null: picking; a number: preparing that stop
  const [idea, setIdea] = useState<Record<string, number>>({});
  const [sheet, setSheet] = useState(false);
  const [saving, setSaving] = useState<'idle' | 'busy' | 'failed'>('idle');

  useEffect(() => {
    let active = true;
    setState('loading');
    void (async () => {
      try {
        const [choices, saved] = await Promise.all([dayPlan.choices(), dayPlan.today().catch(() => ({ stops: null }))]);
        if (!active) return;
        setAccounts(choices.accounts);
        setDiscovery(choices.prospecting_enabled === true);
        setIds((saved.stops ?? []).filter((s) => s.type === 'account' && choices.accounts.some((a) => a.id === s.id)).map((s) => s.id));
        setKept((saved.stops ?? []).filter((s) => s.type === 'prospect'));
        setDone((saved.stops ?? []).filter((s) => s.done).map((s) => s.type + s.id));
        setState('ready');
      } catch (e) { if (active) setState(isQuickBooksNotConnected(e) ? 'no_quickbooks' : 'error'); }
    })();
    return () => { active = false; };
  }, [round]);

  const picked = useMemo(() => ids.map((id) => accounts?.find((a) => a.id === id)).filter((a): a is PlanAccount => Boolean(a)), [ids, accounts]);
  const route = useMemo(() => orderRoute(picked), [picked]);
  const near = useMemo(() => suggest(accounts ?? [], picked), [accounts, picked]);
  // One new place per route, close to the first stop. It asks again only when that stop changes.
  const start = route.find((a) => a.point);
  const startKey = discovery && start?.point ? start.point.join(',') : '';
  useEffect(() => {
    if (!startKey || kept.length) return undefined;
    let active = true;
    setLead(null); setLeadIn(false);
    dayPlan.prospects(startKey.split(',').map(Number) as [number, number]).then((r) => { if (active) setLead(r.items[0] ?? null); }).catch(() => { /* A new place is extra. */ });
    return () => { active = false; };
  }, [startKey, kept.length]);

  const flip = (id: string) => { setIds((old) => (old.includes(id) ? old.filter((x) => x !== id) : [...old, id])); setSaving('idle'); };
  const total = route.reduce((sum, a, i) => sum + (i && a.point && route[i - 1].point ? miles(route[i - 1].point!, a.point) : 0), 0);
  const known = route.every((a) => a.point);
  const count = route.length + kept.length + (leadIn && lead ? 1 : 0);
  const offer = (a: PlanAccount) => a.ideas[(idea[a.id] ?? 0) % Math.max(a.ideas.length, 1)];
  // On the route, a stop without an open note still says why it was worth picking.
  const follow = (a: PlanAccount) => (a.follow_up?.text ?? reason(a, lang)?.text ?? '').slice(0, 500);

  async function finish() {
    const stops: SavedStop[] = route.map((a) => ({ type: 'account', id: a.id, name: a.name.slice(0, 200), follow_up: follow(a), offer: (offer(a)?.name ?? '').slice(0, 200), done: done.includes('account' + a.id) }));
    stops.push(...kept);
    if (leadIn && lead) stops.push({ type: 'prospect', id: `${lead.state}:${lead.permit}`, name: lead.name.slice(0, 200), address: [lead.street, lead.city, lead.zip].filter(Boolean).join(', ').slice(0, 300), license_type: lead.license_type.slice(0, 150), done: false });
    setSaving('busy');
    try { await dayPlan.save(stops); navigate('/'); } catch { setSaving('failed'); }
  }

  const top = useRef<HTMLDivElement>(null);
  useEffect(() => { if (top.current) top.current.scrollTop = 0; }, [at]);
  const now = at === null ? null : route[at];
  const back = () => { if (at === null) navigate('/'); else setAt(at > 0 ? at - 1 : null); };
  const heading = now ? tl('Get ready', 'Prepárese') : tl('Plan my day', 'Planear mi día');
  const sub = now ? tl(`Stop ${at! + 1} of ${route.length}`, `Parada ${at! + 1} de ${route.length}`) : tl('Pick your stops', 'Escoja sus paradas');
  const row = (a: PlanAccount, where: string) => {
    const why = reason(a, lang);
    return <li key={a.id}><button type="button" onClick={() => flip(a.id)} aria-label={tl(`Add ${a.name}`, `Agregar ${a.name}`)} className={`${CARD} flex w-full items-center gap-3 p-3 text-left hover:border-accent`}>
      <span className="min-w-0 flex-1 text-sm"><strong className="block text-base text-ink">{a.name}</strong>
        {why && <span className={`block font-semibold ${why.bad ? 'text-[#912018]' : 'text-[#93370d]'}`}>{why.text}</span>}
        <span className="block text-muted">{where}</span></span>
      <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-accent-soft text-accent-strong"><Plus size={22} aria-hidden="true" /></span></button></li>;
  };
  const rest = (accounts ?? []).filter((a) => !ids.includes(a.id) && a.name.toLowerCase().includes(query.trim().toLowerCase()));

  return <div ref={top} className="h-full overflow-y-auto bg-canvas"><div className="mx-auto flex max-w-xl flex-col gap-4 p-4 pb-8 text-ink">
    <header className="flex items-center gap-2"><button type="button" aria-label={tl('Back', 'Atrás')} onClick={back} className="-ml-2 flex h-11 w-11 items-center justify-center rounded-full hover:bg-hover"><ArrowLeft size={22} aria-hidden="true" /></button>
      <div><h1 className="text-2xl font-bold tracking-tight">{heading}</h1><p className="text-sm text-muted">{sub}</p></div></header>

    {state === 'loading' && <p role="status" className="text-muted">{tl('Looking at your customers, payments and notes…', 'Revisando sus clientes, pagos y notas…')}</p>}
    {state === 'no_quickbooks' && <ConnectQuickBooks />}
    {state === 'error' && <div className={CARD}><p role="alert">{tl('Your customers could not be read right now.', 'No se pudieron leer sus clientes en este momento.')}</p><button type="button" className={`${SIDE} mt-3`} onClick={() => reload((n) => n + 1)}>{tl('Try again', 'Intentar de nuevo')}</button></div>}

    {state === 'ready' && accounts && !now && (accounts.length === 0 ? <p className={CARD}>{tl('No customers are assigned to you yet.', 'Todavía no tiene clientes asignados.')}</p> : <>
      <Spots accounts={accounts} route={route} />
      {route.length > 0 ? <section className="flex flex-col gap-2"><h2 className="font-semibold">{tl('Your stops, in order', 'Sus paradas, en orden')}
        {known && route.length > 1 && <span className="font-normal text-muted"> · {tl(`${total.toFixed(1)} miles in a straight line`, `${total.toFixed(1)} millas en línea recta`)}</span>}</h2>
        <ul className="flex flex-wrap gap-2">{route.map((a, i) => <li key={a.id}><button type="button" onClick={() => flip(a.id)} aria-label={tl(`Remove ${a.name}`, `Quitar ${a.name}`)} className="flex min-h-11 items-center gap-2 rounded-full bg-accent px-4 text-sm font-semibold text-white">{i + 1}. {a.name}<X size={16} aria-hidden="true" /></button></li>)}
          {kept.map((s) => <li key={s.id}><button type="button" onClick={() => setKept([])} aria-label={tl(`Remove ${s.name}`, `Quitar ${s.name}`)} className="flex min-h-11 items-center gap-2 rounded-full bg-[#067647] px-4 text-sm font-semibold text-white">{tl('New', 'Nuevo')}: {s.name}<X size={16} aria-hidden="true" /></button></li>)}</ul></section>
        : pickBest(accounts).length > 0 && <button type="button" onClick={() => setIds(pickBest(accounts).map((a) => a.id))} className="min-h-13 rounded-xl border border-accent bg-accent-soft font-bold text-accent-strong">{tl(`Pick my best ${pickBest(accounts).length} for me`, `Escoja mis mejores ${pickBest(accounts).length}`)}</button>}

      <section className="flex flex-col gap-2"><h2 className="font-semibold">{route.length ? tl('Close by. Make the trip count:', 'Cerca. Aproveche el viaje:') : tl('Or start with one', 'O empiece con uno')}</h2>
        <ul className="flex flex-col gap-2">{near.map((n) => row(n.account, n.miles !== null && n.to ? tl(`${n.miles.toFixed(1)} mi from ${n.to.name}`, `a ${n.miles.toFixed(1)} mi de ${n.to.name}`) : n.to ? tl(`Same ZIP code as ${n.to.name}`, `Mismo código postal que ${n.to.name}`) : n.account.city))}
          {route.length > 0 && lead && !kept.length && <li><button type="button" aria-pressed={leadIn} onClick={() => setLeadIn(!leadIn)} className={`${CARD} flex w-full items-center gap-3 border-dashed p-3 text-left ${leadIn ? 'border-[#067647] bg-[#ecfdf3]' : 'border-accent'}`}>
            <span className="min-w-0 flex-1 text-sm"><span className="rounded-md bg-accent-soft px-2 py-0.5 text-xs font-semibold text-accent-strong">{tl('New', 'Nuevo')}</span><strong className="mt-1 block text-base">{lead.name}</strong>
              <span className="block text-muted">{tl('Licensed and not matched to a customer. Confirm before you sell.', 'Con licencia y sin coincidir con un cliente. Confirme antes de vender.')}</span><span className="block text-muted">{lead.street} · {lead.miles.toFixed(1)} mi</span></span>
            <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-full bg-accent-soft text-accent-strong">{leadIn ? <Check size={22} aria-hidden="true" /> : <Plus size={22} aria-hidden="true" />}</span></button></li>}</ul>
        {route.length > 0 && !near.length && <p className="text-sm text-muted">{tl('No other customer is known to be close.', 'No hay otro cliente que se sepa que esté cerca.')}</p>}
        {!route.length && accounts.some((a) => !a.point) && <p className="text-sm text-muted">{tl('Some customers have no license linked, so their exact place is unknown. They are matched by ZIP code.', 'Algunos clientes no tienen licencia vinculada y no se conoce su lugar exacto. Se comparan por código postal.')}</p>}
        <button type="button" aria-expanded={all} onClick={() => setAll(!all)} className="min-h-11 text-sm font-semibold text-accent-strong">{all ? tl('Hide the full list', 'Ocultar la lista completa') : tl('See all my customers', 'Ver todos mis clientes')}</button>
        {all && <><input value={query} onChange={(e) => setQuery(e.target.value)} aria-label={tl('Find customer', 'Buscar cliente')} placeholder={tl('Find customer', 'Buscar cliente')} className="min-h-12 rounded-xl border border-line-strong bg-white px-4 text-base" />
          <ul className="flex flex-col gap-2">{rest.slice(0, 50).map((a) => row(a, a.city))}</ul>{rest.length > 50 && <p className="text-sm text-muted">{tl(`Showing 50 of ${rest.length}. Type a name to find others.`, `Mostrando 50 de ${rest.length}. Escriba un nombre para buscar otros.`)}</p>}</>}
      </section>
      <div className="sticky bottom-0 bg-canvas py-2"><button type="button" className={MAIN} disabled={!route.length || count > 25} onClick={() => setAt(0)}>{!route.length ? tl('Pick at least one stop', 'Escoja al menos una parada')
        : count > 25 ? tl('25 stops at most', 'Máximo 25 paradas') : tl(`Get ready for ${count} ${count === 1 ? 'visit' : 'visits'}`, `Preparar ${count} ${count === 1 ? 'visita' : 'visitas'}`)}</button></div>
    </>)}

    {now && <>
      <div aria-hidden="true" className="flex gap-1.5">{route.map((a, i) => <span key={a.id} className={`h-1.5 flex-1 rounded-full ${i <= at! ? 'bg-accent' : 'bg-line-strong'}`} />)}</div>
      <div><h2 className="text-xl font-bold">{now.name}</h2>{reason(now, lang) && <p className="text-sm font-semibold text-[#93370d]">{reason(now, lang)!.text}</p>}</div>
      <section className={CARD}><h3 className="text-sm font-semibold text-muted">{tl('Follow up on this', 'Dé seguimiento a esto')}</h3>
        {now.follow_up ? <><p className="mt-1 whitespace-pre-line text-base font-semibold">{now.follow_up.text}</p><p className="text-sm text-muted">{tl(`From your visit on ${formatDate(lang, now.follow_up.date + 'T12:00:00')}`, `De su visita del ${formatDate(lang, now.follow_up.date + 'T12:00:00')}`)}</p></>
          : <p className="mt-1">{tl('Nothing open.', 'Nada pendiente.')}</p>}
        {now.last_note && <p className="mt-2 border-t border-line pt-2 text-sm text-muted">{tl('Last note', 'Última nota')} ({formatDate(lang, now.last_note.date + 'T12:00:00')}): {now.last_note.text}</p>}</section>
      <section className={CARD}><h3 className="text-sm font-semibold text-muted">{tl('Something new to offer', 'Algo nuevo que ofrecer')}</h3>
        {offer(now) ? <><p className="mt-1 text-lg font-bold">{offer(now).name}</p>
          <p className="text-sm text-muted">{tl(`${offer(now).stores} of your other customers with the same license bought it in the last 90 days. This one has not in a year.`, `${offer(now).stores} de sus otros clientes con la misma licencia lo compraron en los últimos 90 días. Este no lo ha comprado en un año.`)}</p>
          <div className="mt-3 flex gap-2">{now.ideas.length > 1 && <button type="button" className={SIDE} onClick={() => setIdea((old) => ({ ...old, [now.id]: (old[now.id] ?? 0) + 1 }))}>{tl('Try another', 'Ver otro')}</button>}
            <button type="button" className={SIDE} onClick={() => setSheet(true)}>{tl('See sell sheet', 'Ver hoja de venta')}</button></div></>
          : <p className="mt-1">{now.license_linked ? tl('No clear idea yet. Your similar customers buy what this one already buys.', 'Aún no hay una idea clara. Sus clientes parecidos compran lo mismo que este.')
            : tl('Ask the owner to link this customer’s license. Then Lion BI can suggest products it may sell.', 'Pida al dueño que vincule la licencia de este cliente. Así Lion BI podrá sugerir productos que puede vender.')}</p>}</section>
      {saving === 'failed' && <p role="alert" className="text-sm font-semibold text-[#912018]">{tl('Your plan was not saved. Please try again.', 'Su plan no se guardó. Intente de nuevo.')}</p>}
      <button type="button" className={MAIN} disabled={saving === 'busy'} onClick={() => (at! < route.length - 1 ? setAt(at! + 1) : void finish())}>{at! < route.length - 1 ? tl('Looks good, next stop', 'Bien, siguiente parada') : tl('Start my day', 'Empezar mi día')}</button>
      {at! < route.length - 1 && <button type="button" className="min-h-11 text-sm font-semibold text-accent-strong" disabled={saving === 'busy'} onClick={() => void finish()}>{tl('Accept all and start', 'Aceptar todo y empezar')}</button>}
      {sheet && offer(now) && <SellSheet account={now} item={offer(now)} close={() => setSheet(false)} />}
    </>}
  </div></div>;
}
