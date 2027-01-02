import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowUpRight, ChevronRight, X } from 'lucide-react';
import { Link } from 'react-router-dom';
import { useAuth } from '../../hooks/useAuth';
import { centsText, matches, nextKind, readDetail, rowsOf, useDig, type Detail, type Doc, type Kind, type Place, type Row, type Step } from '../../lib/dig';
import { formatDate, tl, useT, type Lang } from '../../lib/i18n';
import { datesText } from '../../lib/period';
import { isQuickBooksNotConnected } from '../../lib/quickbooks';
import { ConnectQuickBooks } from '../ui/ConnectQuickBooks';

const SHOWN = 100;
const kindName = (k: Kind): string => ({
  rep: tl('Reps', 'Vendedores'), account: tl('Customers', 'Clientes'), brand: tl('Brands', 'Marcas'), item: tl('Products', 'Productos'),
  state: tl('States', 'Estados'), territory: tl('Territories', 'Territorios'), document: tl('Invoices', 'Facturas'),
}[k]);
const nobody = (k: Kind): string => ({
  rep: tl('No rep', 'Sin vendedor'), brand: tl('No brand', 'Sin marca'), state: tl('State unknown', 'Estado desconocido'),
  territory: tl('No territory', 'Sin territorio'), account: tl('No customer', 'Sin cliente'), item: tl('No product', 'Sin producto'), document: tl('No number', 'Sin número'),
}[k]);
const paper = (d: Doc): string => {
  const what = { invoice: tl('Invoice', 'Factura'), receipt: tl('Sales receipt', 'Recibo de venta'), credit: tl('Credit', 'Crédito') }[d.kind];
  return d.number ? `${what} ${d.number}` : what;
};

function label(d: Detail, step: Step): string {
  if (step.kind === 'document') { const doc = d.documents.find((x) => x.key === step.key); return doc ? paper(doc) : nobody('document'); }
  if (step.key.startsWith('name=')) return step.key.slice(5);
  const found = step.kind === 'rep' ? d.reps.find((x) => x.key === step.key)?.name : step.kind === 'account' ? d.accounts.find((x) => x.key === step.key)?.name
    : step.kind === 'item' ? d.items.find((x) => x.key === step.key)?.name : step.key;
  // An assigned rep with no key is nobody; a customer with no sales here has no name to show.
  return step.key ? found || tl('No sales in these dates', 'Sin ventas en estas fechas') : nobody(step.kind);
}

function Papers({ d, doc, lang, open }: { d: Detail; doc: Doc; lang: Lang; open: (steps: Step[]) => void }) {
  const index = d.documents.indexOf(doc);
  const account = d.accounts[doc.account], rep = d.reps[doc.rep];
  const lines = d.lines.filter((l) => l[0] === index);
  const fact = (name: string, value: string) => <div><dt className="text-xs text-slate-600">{name}</dt><dd className="font-medium text-slate-900">{value}</dd></div>;
  const printed = (v?: string | null) => (v == null ? null : centsText(Math.round(Number(v) * 100), lang));
  const owed = doc.balance != null && Number(doc.balance) > 0;
  const link = 'text-left font-medium text-blue-700 hover:underline';
  return <>
    <dl className="grid grid-cols-2 gap-3 rounded-xl border border-slate-200 bg-white p-4 text-sm sm:grid-cols-3">
      {fact(tl('Date', 'Fecha'), formatDate(lang, doc.date))}
      {doc.due && fact(tl('Due', 'Vence'), formatDate(lang, doc.due))}
      {doc.balance != null && fact(tl('Still owed', 'Por pagar'), owed ? printed(doc.balance)! : tl('Paid', 'Pagada'))}
      {doc.total != null && fact(tl('Total with tax', 'Total con impuesto'), printed(doc.total)!)}
      <div><dt className="text-xs text-slate-600">{tl('Customer', 'Cliente')}</dt><dd><button type="button" className={link} onClick={() => open([{ kind: 'account', key: account.key }])}>{account.name}</button></dd></div>
      <div><dt className="text-xs text-slate-600">{tl('Rep', 'Vendedor')}</dt><dd><button type="button" className={link} onClick={() => open([{ kind: 'rep', key: rep.key }])}>{rep.key ? rep.name : nobody('rep')}</button></dd></div>
    </dl>
    <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white"><table className="w-full text-sm">
      <thead><tr className="border-b border-slate-200 text-left text-xs text-slate-600"><th className="px-3 py-2 font-medium">{tl('Product', 'Producto')}</th>
        <th className="px-3 py-2 text-right font-medium">{tl('Quantity', 'Cantidad')}</th><th className="px-3 py-2 text-right font-medium">{tl('Amount', 'Monto')}</th></tr></thead>
      <tbody className="divide-y divide-slate-100">{lines.map(([, item, cents, qty], i) => <tr key={i}>
        <td className="px-3 py-2"><button type="button" className={link} onClick={() => open([{ kind: 'item', key: d.items[item].key }])}>{d.items[item].name}</button>
          {d.items[item].sku && <span className="block text-xs text-slate-600">{d.items[item].sku}</span>}</td>
        <td className="px-3 py-2 text-right tabular-nums">{qty ?? '—'}</td><td className="whitespace-nowrap px-3 py-2 text-right tabular-nums">{centsText(cents, lang)}</td></tr>)}</tbody>
    </table></div>
    <p className="text-xs text-slate-600">{tl('Amounts are before sales tax. Press a product to see who else buys it.', 'Montos antes de impuestos. Toque un producto para ver quién más lo compra.')}</p>
  </>;
}

function Body({ d, place, open }: { d: Detail; place: Place; open: (next: Partial<Place>) => void }) {
  const { lang } = useT();
  const { role } = useAuth();
  const [all, setAll] = useState(false);
  const own = d.scope === 'own_accounts';
  const { steps } = place;
  const last = steps[steps.length - 1];
  const doc = last?.kind === 'document' ? d.documents.find((x) => x.key === last.key) : undefined;
  const by = place.by ?? nextKind(steps, own);
  const at = steps.map((s) => `${s.kind}=${s.key}`).join('~') + by;
  useEffect(() => setAll(false), [at]);
  // An opened invoice shows all its products, so its total is the whole invoice.
  const total = useMemo(() => {
    const within = doc ? steps.slice(-1) : steps;
    return d.lines.reduce((sum, line) => (matches(d, line, within) ? sum + line[2] : sum), 0);
  }, [d, steps, doc]);
  const rows = useMemo(() => (doc ? [] : rowsOf(d, steps, by)), [d, steps, by, doc]);
  const used = (k: Kind) => steps.some((s) => s.kind === k);
  const choices = (['rep', 'account', 'brand', 'item', 'state', 'document'] as const).filter((k) => !used(k) && !(own && k === 'rep') && !(k === 'state' && used('account')) && !(k === 'brand' && used('item')));
  const most = Math.max(...rows.map((r) => Math.abs(r.cents)), 1);
  const name = (r: Row) => (r.doc ? paper(r.doc) : r.key ? r.name : nobody(by));
  const note = (r: Row) => (r.doc ? [formatDate(lang, r.doc.date), !used('account') && d.accounts[r.doc.account].name,
    Number(r.doc.balance ?? 0) > 0 && tl('not fully paid', 'sin pagar del todo')].filter(Boolean).join(' · ')
    : [r.detail, tl(`${r.documents} ${r.documents === 1 ? 'sale' : 'sales'}`, `${r.documents} ${r.documents === 1 ? 'venta' : 'ventas'}`)].filter(Boolean).join(' · '));
  // The full report knows reps by name and has no states or territories.
  const report = new URLSearchParams({ period: 'custom', from: place.start, to: place.end });
  for (const s of steps) if (['account', 'brand', 'item', 'rep'].includes(s.kind) && s.key) report.set(s.kind === 'account' ? 'customer' : s.kind === 'item' ? 'product' : s.kind, s.kind === 'rep' ? label(d, s) : s.key);
  return <>
    <p className="text-3xl font-semibold tabular-nums text-slate-900">{centsText(total, lang)}</p>
    {(d.invoices_invalid ?? 0) > 0 && <p role="status" className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">{tl(`Sales that could not be used and are not here: ${d.invoices_invalid}`, `Ventas que no se pudieron usar y no están aquí: ${d.invoices_invalid}`)}</p>}
    {doc ? <Papers d={d} doc={doc} lang={lang} open={(next) => open({ steps: next, by: undefined })} /> : <>
      {last?.kind === 'document' ? null : <div role="group" aria-label={tl('Show by', 'Ver por')} className="flex flex-wrap gap-1.5">
        {choices.map((k) => <button key={k} type="button" aria-pressed={by === k} onClick={() => open({ by: k })}
          className={`min-h-9 rounded-lg border px-3 text-sm font-medium ${by === k ? 'border-blue-600 bg-blue-600 text-white' : 'border-slate-300 bg-white text-slate-700 hover:bg-slate-50'}`}>{kindName(k)}</button>)}
      </div>}
      {rows.length === 0 ? <p className="rounded-xl border border-slate-200 bg-white p-4 text-sm text-slate-600">{tl('No sales here in these dates.', 'No hay ventas aquí en estas fechas.')}</p>
        : <ul className="divide-y divide-slate-100 overflow-hidden rounded-xl border border-slate-200 bg-white">
          {(all ? rows : rows.slice(0, SHOWN)).map((r) => <li key={r.key}><button type="button" onClick={() => open({ steps: [...steps, { kind: by, key: r.key }], by: undefined })}
            className="flex min-h-14 w-full items-center gap-3 px-4 py-2 text-left text-sm hover:bg-slate-50 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-blue-600">
            <span className="min-w-0 flex-1"><span className="block break-words font-medium text-slate-900">{name(r)}</span><span className="block text-xs text-slate-600">{note(r)}</span>
              {!r.doc && <span aria-hidden="true" className="mt-1 block h-1 rounded-full bg-slate-100"><span className={`block h-1 rounded-full ${r.cents < 0 ? 'bg-red-600' : 'bg-blue-600'}`} style={{ width: `${Math.abs(r.cents) / most * 100}%` }} /></span>}</span>
            <span className="shrink-0 font-semibold tabular-nums text-slate-900">{centsText(r.cents, lang)}</span>
            <ChevronRight size={16} aria-hidden="true" className="shrink-0 text-slate-500" /></button></li>)}
        </ul>}
      {rows.length > SHOWN && !all && <button type="button" onClick={() => setAll(true)} className="min-h-9 text-sm font-semibold text-blue-700">{tl(`Show all ${rows.length}`, `Ver los ${rows.length}`)}</button>}
    </>}
    <p className="text-xs text-slate-600">{tl('After credits, refunds and discounts, before sales tax. From QuickBooks, not reconciled.', 'Después de créditos, reembolsos y descuentos, antes de impuestos. Según QuickBooks, sin conciliar.')}
      {own && tl(' Only your customers.', ' Solo sus clientes.')}</p>
    {(role === 'owner' || role === 'manager') && <Link to={`/insights/sales-report?${report}`} className="inline-flex min-h-9 items-center gap-1 text-sm font-semibold text-blue-700">{tl('Compare with last year', 'Comparar con el año pasado')}<ArrowUpRight size={15} aria-hidden="true" /></Link>}
  </>;
}

/** Opens over whatever screen is showing. Back goes up one level; closing leaves the screen as it was. */
export function DigPanel() {
  const { lang } = useT();
  const { hasPermission } = useAuth();
  const { place, open, close } = useDig();
  const allowed = hasPermission('view_own_accounts');
  const box = useRef<HTMLDialogElement>(null);
  const scroll = useRef<HTMLDivElement>(null);
  const [data, setData] = useState<Detail | null>(null);
  const [problem, setProblem] = useState<'connect' | 'error' | null>(null);
  const [round, setRound] = useState(0);
  const shown = Boolean(place && allowed), start = place?.start, end = place?.end;
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    if (shown && !el.open) { if (el.showModal) el.showModal(); else el.setAttribute('open', ''); }
    if (!shown && el.open) { if (el.close) el.close(); else el.removeAttribute('open'); }
  }, [shown]);
  useEffect(() => {
    if (!shown || !start || !end) return undefined;
    let active = true;
    setData(null); setProblem(null);
    readDetail(start, end).then((d) => { if (active) setData(d); })
      .catch((e) => { if (active) setProblem(isQuickBooksNotConnected(e) ? 'connect' : 'error'); });
    return () => { active = false; };
  }, [shown, start, end, round]);
  const steps = place?.steps ?? [];
  const at = steps.map((s) => `${s.kind}=${s.key}`).join('~');
  useEffect(() => { scroll.current?.scrollTo?.(0, 0); }, [at]);
  if (!allowed) return null;
  const crumb = 'min-h-8 max-w-full truncate rounded text-left';
  return <dialog ref={box} aria-label={tl('Sales details', 'Detalle de ventas')} onCancel={(e) => { e.preventDefault(); close(); }}
    onClick={(e) => { if (e.target === e.currentTarget) close(); }}
    className="fixed inset-y-0 left-auto right-0 m-0 h-dvh max-h-none w-full max-w-xl border-l border-slate-200 bg-slate-50 p-0 text-slate-900 shadow-2xl backdrop:bg-slate-900/40">
    {shown && place && <div className="flex h-full flex-col">
      <header className="flex items-start gap-2 border-b border-slate-200 bg-white px-4 py-3">
        <div className="min-w-0 flex-1">
          <nav aria-label={tl('Where you are', 'Dónde está')}><ol className="flex flex-wrap items-center gap-x-1 text-sm">
            {[null, ...steps].map((s, i) => <li key={i} className="flex min-w-0 max-w-full items-center gap-1">
              {i > 0 && <ChevronRight size={14} aria-hidden="true" className="shrink-0 text-slate-400" />}
              {i === steps.length ? <span aria-current="page" className={`${crumb} flex items-center font-semibold`}>{s ? (data ? label(data, s) : '…') : tl('Sales', 'Ventas')}</span>
                : <button type="button" className={`${crumb} text-blue-700 hover:underline`} onClick={() => open({ start: place.start, end: place.end, steps: steps.slice(0, i) })}>{s ? (data ? label(data, s) : '…') : tl('Sales', 'Ventas')}</button>}
            </li>)}
          </ol></nav>
          <p className="text-xs text-slate-600">{datesText(place, lang)}</p>
        </div>
        <button type="button" aria-label={tl('Close details', 'Cerrar detalle')} onClick={close} className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg hover:bg-slate-100"><X size={20} aria-hidden="true" /></button>
      </header>
      <div ref={scroll} className="flex-1 space-y-4 overflow-y-auto p-4">
        {problem === 'connect' ? <ConnectQuickBooks /> : problem ? <div role="alert" className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
          {tl('These sales could not be read. This does not mean they are zero.', 'No se pudieron leer estas ventas. Esto no significa que sean cero.')}{' '}
          <button type="button" className="font-semibold underline" onClick={() => setRound((n) => n + 1)}>{tl('Try again', 'Intentar de nuevo')}</button></div>
          : !data ? <p role="status" className="text-sm text-slate-600">{tl('Reading these sales from QuickBooks… After this, every click is instant.', 'Leyendo estas ventas de QuickBooks… Después, cada clic es inmediato.')}</p>
            : <Body d={data} place={place} open={(next) => open({ ...place, ...next })} />}
      </div>
    </div>}
  </dialog>;
}
