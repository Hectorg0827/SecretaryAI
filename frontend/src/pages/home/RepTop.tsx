/**
 * The first thing a sales rep sees: up or down, how much is missing, how many
 * customers are about to be past due, and today's stops.
 */
import { useEffect, useState } from 'react';
import { ArrowDown, ArrowUp, ChevronRight, Route } from 'lucide-react';
import { Link } from 'react-router-dom';
import { dayPlan, type SavedStop } from '../../lib/dayPlan';
import { readDeviceCopy, writeDeviceCopy } from '../../lib/deviceCopy';
import { formatCurrency, tl, useT, type Lang } from '../../lib/i18n';
import { ready, type FigureSet, type MyCustomers } from './figures';

type Seen = Extract<MyCustomers, { state: 'observed' }>;
const dollars = (lang: Lang, value: string | number) => formatCurrency(lang, Math.abs(Number(value)), 'USD', { maximumFractionDigits: 0 });

/** The words on the card. Without a goal it compares with the same dates last year. */
export function card(d: Seen, lang: Lang): { up: boolean | null; big: string; line: string; push: string; pct: number | null } {
  const { pace } = d;
  if (pace) {
    const amount = (v: string) => pace.unit === 'dollars' ? dollars(lang, v)
      : tl(`${Math.abs(Number(v)).toLocaleString('en-US')} ${Math.abs(Number(v)) === 1 ? 'case' : 'cases'}`, `${Math.abs(Number(v)).toLocaleString('es-419')} ${Math.abs(Number(v)) === 1 ? 'caja' : 'cajas'}`);
    const gap = Number(pace.gap), done = Number(pace.to_go) === 0;
    return {
      up: gap >= 0 || done, pct: Math.max(0, Math.min(100, (Number(pace.sold) / Number(pace.goal)) * 100)),
      big: done ? tl('Goal reached!', '¡Meta cumplida!') : gap === 0 ? tl('Right on pace', 'Justo a tiempo')
        : gap > 0 ? tl(`${amount(pace.gap)} ahead`, `${amount(pace.gap)} arriba`) : tl(`${amount(pace.gap)} behind`, `${amount(pace.gap)} abajo`),
      line: pace.unit === 'dollars' ? tl(`${amount(pace.sold)} of ${amount(pace.goal)}`, `${amount(pace.sold)} de ${amount(pace.goal)}`)
        : tl(`${Number(pace.sold).toLocaleString('en-US')} of ${amount(pace.goal)}`, `${Number(pace.sold).toLocaleString('es-419')} de ${amount(pace.goal)}`),
      push: done ? tl('Everything from here is extra.', 'Todo lo que venda ahora es extra.')
        : tl(`${amount(pace.to_go)} more to reach your goal. Selling days left: ${pace.days_left}.`, `Le faltan ${amount(pace.to_go)} para su meta. Días de venta que quedan: ${pace.days_left}.`),
    };
  }
  const change = Number(d.sales) - Number(d.last_year);
  if (Number(d.last_year) <= 0) return { up: null, pct: null, big: dollars(lang, d.sales), line: tl('No sales on the same dates last year', 'Sin ventas en las mismas fechas del año pasado'), push: '' };
  return { up: change >= 0, pct: null,
    big: change === 0 ? tl('Same as last year', 'Igual que el año pasado') : change > 0 ? tl(`Up ${dollars(lang, change)}`, `Arriba ${dollars(lang, change)}`) : tl(`Down ${dollars(lang, change)}`, `Abajo ${dollars(lang, change)}`),
    line: tl(`${dollars(lang, d.sales)} so far`, `${dollars(lang, d.sales)} hasta hoy`),
    push: tl(`Last year on the same dates: ${dollars(lang, d.last_year)}`, `El año pasado en las mismas fechas: ${dollars(lang, d.last_year)}`) };
}

function SalesCard({ data }: { data: Seen }) {
  const { lang } = useT();
  const c = card(data, lang);
  const Arrow = c.up === false ? ArrowDown : ArrowUp;
  return <Link to="/sales-desk?tab=scorecards&period=mtd" data-tone={c.up === null ? 'none' : c.up ? 'up' : 'down'}
    className={`flex flex-col gap-2.5 rounded-2xl p-5 text-white shadow-sm focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 ${c.up === null ? 'bg-slate-700' : c.up ? 'bg-[#067647]' : 'bg-[#b42318]'}`}>
    <span className="text-sm font-semibold">{tl('My customers’ sales this month', 'Ventas de mis clientes este mes')}</span>
    <span className="flex items-center gap-3">
      {c.up !== null && <span className={`flex h-11 w-11 shrink-0 items-center justify-center rounded-full bg-white ${c.up ? 'text-[#067647]' : 'text-[#b42318]'}`}><Arrow size={26} strokeWidth={3} aria-hidden="true" /></span>}
      <strong className="text-3xl font-bold leading-tight tracking-tight">{c.big}</strong>
    </span>
    {c.pct !== null && <span aria-hidden="true" className="block h-3 overflow-hidden rounded-full bg-white/30"><span className="block h-3 rounded-full bg-white" style={{ width: `${c.pct}%` }} /></span>}
    <strong className="tabular-nums">{c.line}</strong>
    {c.push && <span className="text-sm">{c.push}</span>}
  </Link>;
}

function Alert({ count, view, text, tone }: { count: number; view: string; text: string; tone: string }) {
  return <Link to={`/sales-desk?tab=field&view=${view}`} className={`flex min-h-14 items-center gap-3 rounded-2xl border-2 px-4 py-2.5 font-semibold focus-visible:outline-2 focus-visible:outline-blue-600 ${tone}`}>
    <strong className="flex h-9 min-w-9 shrink-0 items-center justify-center rounded-full bg-current px-2 text-lg"><span className="text-white">{count}</span></strong>
    <span className="flex-1">{text}</span><ChevronRight size={20} aria-hidden="true" />
  </Link>;
}

function Stops({ stops, onChange }: { stops: SavedStop[]; onChange: (next: SavedStop[]) => void }) {
  const [error, setError] = useState(false);
  const [busy, setBusy] = useState(false);
  const mark = async (n: number) => {
    const next = stops.map((s, i) => (i === n ? { ...s, done: !s.done } : s));
    setBusy(true); setError(false); onChange(next);
    try { await dayPlan.save(next); writeDeviceCopy('route', next); } catch { onChange(stops); setError(true); } finally { setBusy(false); }
  };
  return <section aria-labelledby="rep-route" className="flex flex-col gap-3">
    <div className="flex items-baseline justify-between"><h2 id="rep-route" className="text-lg font-semibold text-ink">{tl('My route', 'Mi ruta')}</h2>
      <span className="text-sm text-muted">{tl(`${stops.filter((s) => s.done).length} of ${stops.length} done`, `${stops.filter((s) => s.done).length} de ${stops.length} hechas`)}</span></div>
    {error && <p role="alert" className="text-sm text-red-800">{tl('Not saved. Please try again.', 'No se guardó. Intente de nuevo.')}</p>}
    <ol className="flex flex-col gap-3">{stops.map((s, i) => <li key={s.type + s.id} className={`rounded-2xl border border-line bg-white p-4 ${s.done ? 'opacity-70' : ''}`}>
      <div className="flex gap-3">
        <button type="button" disabled={busy} aria-pressed={s.done} aria-label={tl(`Done: ${s.name}`, `Hecho: ${s.name}`)} onClick={() => void mark(i)}
          className={`h-11 w-11 shrink-0 rounded-full border-2 font-bold ${s.done ? 'border-[#067647] bg-[#067647] text-white' : 'border-accent bg-white text-accent-strong'}`}>{s.done ? '✓' : i + 1}</button>
        <div className="min-w-0 flex-1 text-sm">
          <p className="text-base font-semibold text-ink">{s.name}{s.type === 'prospect' && <span className="ml-2 rounded-md bg-accent-soft px-2 py-0.5 text-xs font-semibold text-accent-strong">{tl('New', 'Nuevo')}</span>}</p>
          {s.type === 'prospect' ? <p className="text-muted">{s.address}</p> : <>
            {s.follow_up && <p className="mt-1 text-ink"><b>{tl('Follow up:', 'Seguimiento:')}</b> {s.follow_up}</p>}
            {s.offer && <p className="mt-1 text-ink"><b>{tl('Offer:', 'Ofrecer:')}</b> {s.offer}</p>}
          </>}
        </div>
      </div>
      {s.type === 'account' && <Link to={`/sales-desk?tab=field&customer=${encodeURIComponent(s.id)}`} className="mt-3 flex min-h-11 items-center justify-center rounded-xl bg-accent font-semibold text-white hover:bg-accent-strong">{tl('Open visit and order', 'Abrir visita y pedido')}</Link>}
    </li>)}</ol>
  </section>;
}

export function RepTop({ figures }: { figures: FigureSet }) {
  useT();
  const mine = ready(figures['my-customers']);
  const bills = ready(figures['my-payments']);
  const [stops, setStops] = useState<SavedStop[] | null>(() => { const kept = readDeviceCopy<SavedStop[]>('route'); return Array.isArray(kept) && kept.length ? kept : null; });
  useEffect(() => {
    let active = true;
    dayPlan.today().then((r) => { if (!active) return; const next = r?.stops?.length ? r.stops : null; setStops(next); writeDeviceCopy('route', next); }).catch(() => { /* The route kept on this phone, if any, stays. */ });
    return () => { active = false; };
  }, []);
  if (mine?.state === 'no_customers') return null;
  return <div className="mt-4 flex max-w-xl flex-col gap-4">
    {mine && <SalesCard data={mine} />}
    {figures['my-payments']?.status === 'error' && <p className="text-sm text-muted">{tl('Payments could not be checked right now.', 'No se pudieron revisar los pagos en este momento.')}</p>}
    {bills && bills.due_soon > 0 && <Alert count={bills.due_soon} view="due" tone="border-[#dc6803] bg-[#fffaeb] text-[#93370d]"
      text={bills.due_soon === 1 ? tl('customer will be past due within 7 days', 'cliente se vence en los próximos 7 días') : tl('customers will be past due within 7 days', 'clientes se vencen en los próximos 7 días')} />}
    {bills && bills.past_due > 0 && <Alert count={bills.past_due} view="late" tone="border-[#d92d20] bg-[#fef3f2] text-[#912018]"
      text={bills.past_due === 1 ? tl('customer is already past due', 'cliente ya está vencido') : tl('customers are already past due', 'clientes ya están vencidos')} />}
    <Link to="/plan-day" className="flex min-h-16 items-center gap-4 rounded-2xl bg-accent px-5 py-3 text-white hover:bg-accent-strong focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600">
      <Route size={28} aria-hidden="true" className="shrink-0" />
      <span><strong className="block text-lg">{stops ? tl('Change my plan', 'Cambiar mi plan') : tl('Plan my day', 'Planear mi día')}</strong>
        <span className="text-sm">{tl('Pick stops, see who is close, get ready', 'Escoja paradas, vea quién está cerca, prepárese')}</span></span></Link>
    {stops && <Stops stops={stops} onChange={setStops} />}
  </div>;
}
