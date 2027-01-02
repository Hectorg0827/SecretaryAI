import { useEffect, useState, type ReactNode } from 'react';
import { ChevronRight } from 'lucide-react';
import { useAuth } from '../../hooks/useAuth';
import { useDig, type Step } from '../../lib/dig';
import { formatDate, tl, useT, type Lang } from '../../lib/i18n';
import {
  addUp, inShow, MARGIN_KINDS, marginBy, moneyPath, moneyText, readMoneyData, toCents, useMoney,
  type BillsData, type CashData, type CashEntry, type LeftOut, type MarginData, type MarginKind, type MoneyData, type MoneyPlace, type MoneyStep, type MoneyView, type OwedData, type PrintedLine,
} from '../../lib/money';
import { datesText } from '../../lib/period';
import { isQuickBooksNotConnected } from '../../lib/quickbooks';
import { SidePanel } from './SidePanel';

const SHOWN = 100;
const viewName = (v: MoneyView) => ({ owed: tl('Customers owe you', 'Le deben sus clientes'), bills: tl('Bills to pay', 'Facturas por pagar'),
  cash: tl('Cash forecast', 'Pronóstico de efectivo'), margin: tl('Margin', 'Margen') }[v]);
const marginName = (k: MarginKind) => ({ brand: tl('Brands', 'Marcas'), sku: tl('Products', 'Productos'), account: tl('Customers', 'Clientes'), rep: tl('Reps', 'Vendedores'), territory: tl('States', 'Estados') }[k]);
const invoiceName = (n: string | null) => (n ? tl(`Invoice ${n}`, `Factura ${n}`) : tl('Invoice without a number', 'Factura sin número'));
const billName = (n: string | null) => (n ? tl(`Bill ${n}`, `Factura ${n}`) : tl('Bill without a number', 'Factura sin número'));
const orderName = (n: string | null) => (n ? tl(`Purchase order ${n}`, `Orden de compra ${n}`) : tl('Purchase order', 'Orden de compra'));
const key = (place: MoneyPlace, kind: string) => place.steps.find((s) => s.kind === kind)?.key;
const late = (days: number) => tl(`${days} ${days === 1 ? 'day' : 'days'} late`, `${days} ${days === 1 ? 'día' : 'días'} de atraso`);
const due = (lang: Lang, day: string | null) => (day ? tl(`due ${formatDate(lang, day)}`, `vence el ${formatDate(lang, day)}`) : tl('no due date', 'sin fecha de vencimiento'));

const showName = (show: string, lang: Lang): string => {
  if (show.includes('..')) { const [start, end] = show.split('..'); return tl(`Due ${datesText({ start, end }, lang)}`, `Vence ${datesText({ start, end }, lang)}`); }
  return ({ late: tl('Late', 'Vencido'), week: tl('Due in 7 days', 'Vence en 7 días'), open: tl('All open', 'Todo lo abierto'), days_1_30: tl('1 to 30 days', '1 a 30 días'),
    days_31_60: tl('31 to 60 days', '31 a 60 días'), days_61_90: tl('61 to 90 days', '61 a 90 días'), days_91_plus: tl('Over 90 days', 'Más de 90 días') } as Record<string, string>)[show] ?? show;
};

interface Item { id: string; name: string; note: string; amount: string; go?: () => void; bad?: boolean }
function List({ items, empty }: { items: Item[]; empty: string }) {
  const [all, setAll] = useState(false);
  if (!items.length) return <p className="rounded-xl border border-slate-200 bg-white p-4 text-sm text-slate-600">{empty}</p>;
  const line = 'flex min-h-14 w-full items-center gap-3 px-4 py-2 text-left text-sm';
  return <><ul className="divide-y divide-slate-100 overflow-hidden rounded-xl border border-slate-200 bg-white">
    {(all ? items : items.slice(0, SHOWN)).map((r) => {
      const inside = <><span className="min-w-0 flex-1"><span className="block break-words font-medium text-slate-900">{r.name}</span><span className="block text-xs text-slate-600">{r.note}</span></span>
        <span className={`shrink-0 font-semibold tabular-nums ${r.bad ? 'text-red-700' : 'text-slate-900'}`}>{r.amount}</span></>;
      return <li key={r.id}>{r.go ? <button type="button" onClick={r.go} className={`${line} hover:bg-slate-50 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-blue-600`}>{inside}
        <ChevronRight size={16} aria-hidden="true" className="shrink-0 text-slate-500" /></button> : <div className={line}>{inside}</div>}</li>;
    })}
  </ul>
  {items.length > SHOWN && !all && <button type="button" onClick={() => setAll(true)} className="min-h-9 text-sm font-semibold text-blue-700">{tl(`Show all ${items.length}`, `Ver los ${items.length}`)}</button>}</>;
}

function Chips<K extends string>({ options, value, pick }: { options: [K, string][]; value: K; pick: (k: K) => void }) {
  return <div role="group" aria-label={tl('Show', 'Ver')} className="flex flex-wrap gap-1.5">
    {options.map(([k, name]) => <button key={k} type="button" aria-pressed={value === k} onClick={() => pick(k)}
      className={`min-h-9 rounded-lg border px-3 text-sm font-medium ${value === k ? 'border-blue-600 bg-blue-600 text-white' : 'border-slate-300 bg-white text-slate-700 hover:bg-slate-50'}`}>{name}</button>)}
  </div>;
}

const Big = ({ children }: { children: ReactNode }) => <p className="text-3xl font-semibold tabular-nums text-slate-900">{children}</p>;
const Small = ({ children }: { children: ReactNode }) => <p className="text-xs text-slate-600">{children}</p>;
const linkButton = 'text-left font-medium text-blue-700 hover:underline';

function Facts({ rows }: { rows: [string, string | null | undefined, (() => void)?][] }) {
  return <dl className="grid grid-cols-2 gap-3 rounded-xl border border-slate-200 bg-white p-4 text-sm sm:grid-cols-3">
    {rows.filter(([, v]) => v).map(([name, value, go]) => <div key={name} className="min-w-0"><dt className="text-xs text-slate-600">{name}</dt>
      <dd className="break-words font-medium text-slate-900">{go ? <button type="button" className={linkButton} onClick={go}>{value}</button> : value}</dd></div>)}
  </dl>;
}

function Printed({ lines, currency, lang }: { lines?: PrintedLine[]; currency: string; lang: Lang }) {
  if (!lines?.length) return <p className="text-sm text-slate-600">{tl('QuickBooks gave no lines for this one.', 'QuickBooks no dio el detalle de esta.')}</p>;
  const priced = lines.some((l) => l.amount == null && l.unit_price != null);
  return <div className="overflow-x-auto rounded-xl border border-slate-200 bg-white"><table className="w-full text-sm">
    <thead><tr className="border-b border-slate-200 text-left text-xs text-slate-600"><th className="px-3 py-2 font-medium">{tl('What it is for', 'Concepto')}</th>
      <th className="px-3 py-2 text-right font-medium">{tl('Quantity', 'Cantidad')}</th><th className="px-3 py-2 text-right font-medium">{priced ? tl('Price each', 'Precio unitario') : tl('Amount', 'Monto')}</th></tr></thead>
    <tbody className="divide-y divide-slate-100">{lines.map((l, i) => { const value = priced ? l.unit_price : l.amount; return <tr key={i}>
      <td className="px-3 py-2">{l.name || l.detail || '—'}{l.name && l.detail && l.detail !== l.name && <span className="block text-xs text-slate-600">{l.detail}</span>}</td>
      <td className="px-3 py-2 text-right tabular-nums">{l.quantity ?? '—'}</td><td className="whitespace-nowrap px-3 py-2 text-right tabular-nums">{value == null ? '—' : moneyText(value, currency, lang)}</td></tr>; })}</tbody>
  </table></div>;
}

interface Level<D> { d: D; place: MoneyPlace; open: (place: MoneyPlace) => void; lang: Lang }
/** Replaces one step and drops what was open under it. */
const at = (place: MoneyPlace, ...steps: MoneyStep[]): MoneyPlace => ({ view: place.view, currency: place.currency, steps });
const AGES = ['days_1_30', 'days_31_60', 'days_61_90', 'days_91_plus'];

/** One row per customer or supplier, largest first. */
function grouped<R>(rows: R[], id: (r: R) => string, name: (r: R) => string, amount: (r: R) => string) {
  const found = new Map<string, { name: string; rows: R[] }>();
  rows.forEach((r) => { const g = found.get(id(r)) ?? { name: name(r), rows: [] }; g.rows.push(r); found.set(id(r), g); });
  return [...found].map(([gid, g]) => ({ id: gid, name: g.name, rows: g.rows, sum: addUp(g.rows.map(amount)) }))
    .sort((a, b) => (a.sum === b.sum ? a.name.localeCompare(b.name) : a.sum > b.sum ? -1 : 1));
}

function Owed({ d, place, open, lang }: Level<OwedData>) {
  const { hasPermission } = useAuth();
  const { open: sales } = useDig();
  const show = key(place, 'show') ?? 'late', customer = key(place, 'customer'), invoice = key(place, 'invoice');
  const text = (v: string | bigint) => moneyText(v, d.currency, lang);
  const showStep = { kind: 'show', key: show };
  const one = invoice ? d.invoices.find((i) => i.id === invoice) : undefined;
  if (invoice) return one ? <>
    <Big>{text(one.balance)}</Big>
    <Facts rows={[[tl('Customer', 'Cliente'), one.customer_name, () => open(at(place, { kind: 'show', key: 'open' }, { kind: 'customer', key: one.customer_id }))], [tl('Date', 'Fecha'), one.date && formatDate(lang, one.date)],
      [tl('Due', 'Vence'), one.due_date ? formatDate(lang, one.due_date) : tl('No due date', 'Sin fecha')], [tl('Late', 'Atraso'), one.days_late > 0 ? late(one.days_late) : tl('Not late', 'Sin atraso')],
      [tl('Invoice total', 'Total de la factura'), text(one.total)], [tl('Still owed', 'Por pagar'), text(one.balance)]]} />
    {one.date && hasPermission('view_all') && <button type="button" className={`${linkButton} min-h-9 text-sm`}
      onClick={() => sales({ start: one.date!, end: one.date!, steps: [{ kind: 'account', key: one.customer_id }, { kind: 'document', key: one.id }] })}>{tl('See the products on this invoice', 'Ver los productos de esta factura')}</button>}
  </> : <Gone />;
  const rows = d.invoices.filter((i) => inShow(show, { ...i, late: i.days_late }) && (!customer || i.customer_id === customer));
  const options: [string, string][] = [...(show.includes('..') ? [show] : []), 'late', ...AGES, 'open'].map((s) => [s, showName(s, lang)]);
  return <>
    <Big>{text(addUp(rows.map((i) => i.balance)))}</Big>
    <Chips options={options} value={show} pick={(s) => open(at(place, { kind: 'show', key: s }, ...(customer ? [{ kind: 'customer', key: customer }] : [])))} />
    <List key={show + customer} empty={tl('No unpaid invoices here.', 'No hay facturas sin pagar aquí.')} items={customer
      ? [...rows].sort((a, b) => b.days_late - a.days_late || (a.due_date ?? '9').localeCompare(b.due_date ?? '9')).map((i) => ({ id: i.id, name: invoiceName(i.number), amount: text(i.balance), bad: i.days_late > 60,
        note: [due(lang, i.due_date), i.days_late > 0 && late(i.days_late)].filter(Boolean).join(' · '), go: () => open(at(place, showStep, { kind: 'customer', key: customer }, { kind: 'invoice', key: i.id })) }))
      : grouped(rows, (i) => i.customer_id, (i) => i.customer_name, (i) => i.balance).map((g) => { const oldest = Math.max(...g.rows.map((i) => i.days_late)); return { id: g.id, name: g.name, amount: text(g.sum), bad: oldest > 60,
        note: [tl(`${g.rows.length} ${g.rows.length === 1 ? 'invoice' : 'invoices'}`, `${g.rows.length} ${g.rows.length === 1 ? 'factura' : 'facturas'}`), oldest > 0 && tl(`oldest ${late(oldest)}`, `la más vieja: ${late(oldest)}`)].filter(Boolean).join(' · '),
        go: () => open(at(place, showStep, { kind: 'customer', key: g.id })) }; })} />
  </>;
}

function Bills({ d, place, open, lang }: Level<BillsData>) {
  const show = key(place, 'show') ?? 'open', vendor = key(place, 'vendor'), bill = key(place, 'bill');
  const text = (v: string | bigint) => moneyText(v, d.currency, lang);
  const showStep = { kind: 'show', key: show };
  const one = bill ? d.bills.find((b) => b.source_bill_id === bill) : undefined;
  if (bill) return one ? <>
    <Big>{text(one.balance)}</Big>
    <Facts rows={[[tl('Supplier', 'Proveedor'), one.vendor_name, () => open(at(place, { kind: 'show', key: 'open' }, { kind: 'vendor', key: one.vendor_id }))], [tl('Date', 'Fecha'), one.date && formatDate(lang, one.date)],
      [tl('Due', 'Vence'), one.due_date ? formatDate(lang, one.due_date) : tl('No due date', 'Sin fecha')], [tl('Late', 'Atraso'), one.days_overdue > 0 ? late(one.days_overdue) : tl('Not late', 'Sin atraso')],
      [tl('Bill total', 'Total de la factura'), text(one.total)], [tl('Still to pay', 'Por pagar'), text(one.balance)]]} />
    <Printed lines={one.lines} currency={d.currency} lang={lang} />
  </> : <Gone />;
  if (show === 'credits') {
    const owing = d.vendors.filter((v) => toCents(v.credits_available) > 0n);
    return <><Big>{text(addUp(owing.map((v) => v.credits_available)))}</Big>
      <Small>{tl('Credits your suppliers gave you that are not applied to a bill yet.', 'Créditos de sus proveedores que aún no se aplican a una factura.')}</Small>
      <List empty={tl('No unused credits.', 'No hay créditos sin usar.')} items={owing.map((v) => ({ id: v.vendor_id, name: v.vendor_name, note: tl('See their open bills', 'Ver sus facturas abiertas'), amount: text(v.credits_available),
        go: () => open(at(place, { kind: 'show', key: 'open' }, { kind: 'vendor', key: v.vendor_id })) }))} /></>;
  }
  const rows = d.bills.filter((b) => inShow(show, { ...b, late: b.days_overdue }) && (!vendor || b.vendor_id === vendor));
  const credit = vendor ? d.vendors.find((v) => v.vendor_id === vendor)?.credits_available : undefined;
  const options: [string, string][] = [...(show.includes('..') || AGES.includes(show) ? [show] : []), 'late', 'week', 'open'].map((s) => [s, showName(s, lang)]);
  return <>
    <Big>{text(addUp(rows.map((b) => b.balance)))}</Big>
    {credit && toCents(credit) > 0n && <p className="rounded-lg border border-blue-200 bg-blue-50 p-3 text-sm text-blue-900">{tl(`This supplier also owes you a credit of ${text(credit)} that is not applied yet.`, `Este proveedor también le debe un crédito de ${text(credit)} sin aplicar.`)}</p>}
    <Chips options={options} value={show} pick={(s) => open(at(place, { kind: 'show', key: s }, ...(vendor ? [{ kind: 'vendor', key: vendor }] : [])))} />
    <List key={show + vendor} empty={tl('No open bills here.', 'No hay facturas abiertas aquí.')} items={vendor
      ? [...rows].sort((a, b) => (a.due_date ?? '9').localeCompare(b.due_date ?? '9')).map((b) => ({ id: b.source_bill_id, name: billName(b.doc_number), amount: text(b.balance), bad: b.days_overdue > 0,
        note: [due(lang, b.due_date), b.days_overdue > 0 && late(b.days_overdue)].filter(Boolean).join(' · '), go: () => open(at(place, showStep, { kind: 'vendor', key: vendor }, { kind: 'bill', key: b.source_bill_id })) }))
      : grouped(rows, (b) => b.vendor_id, (b) => b.vendor_name, (b) => b.balance).map((g) => ({ id: g.id, name: g.name, amount: text(g.sum), bad: g.rows.some((b) => b.days_overdue > 0),
        note: [tl(`${g.rows.length} ${g.rows.length === 1 ? 'bill' : 'bills'}`, `${g.rows.length} ${g.rows.length === 1 ? 'factura' : 'facturas'}`), g.rows.some((b) => b.days_overdue > 0) && tl('some late', 'con atraso')].filter(Boolean).join(' · '),
        go: () => open(at(place, showStep, { kind: 'vendor', key: g.id })) }))} />
  </>;
}

const CASH_PARTS = ['collections', 'bills', 'purchase_orders'] as const;
type CashPart = (typeof CASH_PARTS)[number];
const partOf: Record<CashEntry['type'], CashPart> = { invoice: 'collections', bill: 'bills', purchase_order: 'purchase_orders' };
const partName = (p: CashPart) => ({ collections: tl('Money in', 'Entradas'), bills: tl('Bills', 'Facturas'), purchase_orders: tl('Purchase orders', 'Órdenes de compra') }[p]);
const why = (basis?: string) => (({ late: tl('already late, so spread over several weeks', 'ya vencida: se reparte en varias semanas'), customer_history: tl('when this customer usually pays', 'cuando este cliente suele pagar'),
  company_history: tl('when customers usually pay', 'cuando los clientes suelen pagar'), due_date: tl('on its due date', 'en su fecha de vencimiento') } as Record<string, string>)[basis ?? ''] ?? '');

/** Has a date, but after the 13 weeks. */
const isLater = (e: CashEntry) => !e.weeks.length && e.expected !== null;

function Cash({ d, place, open, lang }: Level<CashData>) {
  const text = (v: string | bigint) => moneyText(v, d.currency, lang);
  const part = key(place, 'part'), number = key(place, 'week'), orderId = key(place, 'order');
  const weekStep = { kind: 'week', key: number ?? '' };
  const go = (type: string, id: string, party?: string): (() => void) | undefined => {
    const show = { kind: 'show', key: 'open' };
    if (type === 'invoice') return () => open({ view: 'owed', currency: place.currency, steps: [show, ...(party ? [{ kind: 'customer', key: party }] : []), { kind: 'invoice', key: id }] });
    if (type === 'bill') return () => open({ view: 'bills', currency: place.currency, steps: [show, ...(party ? [{ kind: 'vendor', key: party }] : []), { kind: 'bill', key: id }] });
    return d.entries.some((e) => e.type === 'purchase_order' && e.id === id) ? () => open(at(place, ...place.steps, { kind: 'order', key: id })) : undefined;
  };
  const named = (e: CashEntry) => `${e.name || tl('No name', 'Sin nombre')} · ${{ invoice: invoiceName, bill: billName, purchase_order: orderName }[e.type](e.number)}`;
  if (orderId) {
    const e = d.entries.find((x) => x.type === 'purchase_order' && x.id === orderId);
    return e ? <><Big>{text(e.balance)}</Big>
      <Facts rows={[[tl('Supplier', 'Proveedor'), e.name], [tl('Expected', 'Se espera'), e.expected && formatDate(lang, e.expected)], [tl('Order total', 'Total de la orden'), text(e.balance)]]} />
      <Printed lines={e.lines} currency={d.currency} lang={lang} /></> : <Gone />;
  }
  if (number) {
    const week = d.weeks.find((w) => String(w.week) === number);
    if (!week) return <Gone />;
    const chosen = CASH_PARTS.find((p) => p === part);
    return <>
      <Big>{text(chosen ? week[chosen] : week.closing)}</Big>
      {!chosen && <Small>{tl(`At the end of the week. It starts with ${text(week.opening)}, plus ${text(week.collections)} in, minus ${text(week.bills)} of bills and ${text(week.purchase_orders)} of purchase orders.`,
        `Al final de la semana. Empieza con ${text(week.opening)}, más ${text(week.collections)} de entradas, menos ${text(week.bills)} de facturas y ${text(week.purchase_orders)} de órdenes de compra.`)}</Small>}
      <Chips<'all' | CashPart> options={[['all', tl('Everything', 'Todo')], ...CASH_PARTS.map((p) => [p, partName(p)] as [CashPart, string])]} value={chosen ?? 'all'}
        pick={(p) => open(at(place, ...(p === 'all' ? [] : [{ kind: 'part', key: p }]), weekStep))} />
      {CASH_PARTS.filter((p) => !chosen || p === chosen).map((p) => {
        const inside = d.entries.flatMap((e) => (partOf[e.type] === p ? e.weeks.filter((w) => String(w.week) === number).map((w) => ({ e, amount: w.amount })) : []))
          .sort((a, b) => (addUp([b.amount]) > addUp([a.amount]) ? 1 : -1));
        if (!inside.length && !chosen) return null;
        return <section key={p} aria-label={partName(p)} className="space-y-2">
          {!chosen && <h3 className="flex justify-between text-sm font-semibold text-slate-900"><span>{partName(p)}</span><span className="tabular-nums">{p === 'collections' ? '' : '−'}{text(week[p])}</span></h3>}
          <List empty={tl('Nothing in this week.', 'Nada en esta semana.')} items={inside.map(({ e, amount }) => ({ id: e.type + e.id, name: named(e), amount: text(amount), go: go(e.type, e.id, e.party_id),
            note: [due(lang, e.due_date), why(e.basis), amount !== e.balance && tl(`part of ${text(e.balance)}`, `parte de ${text(e.balance)}`)].filter(Boolean).join(' · ') }))} />
        </section>;
      })}
      {!chosen && !d.entries.some((e) => e.weeks.some((w) => String(w.week) === number)) && <List items={[]} empty={tl('Nothing is expected in this week.', 'No se espera nada en esta semana.')} />}
    </>;
  }
  if (part === 'bank') return <><Big>{d.opening_cash == null ? '—' : text(d.opening_cash)}</Big>
    <List empty={tl('No bank account could be read.', 'No se pudo leer ninguna cuenta bancaria.')} items={d.bank_accounts.map((b, i) => ({ id: String(i), name: b.name, note: tl('Balance in QuickBooks today', 'Saldo en QuickBooks hoy'), amount: text(b.balance) }))} /></>;
  if (part === 'doubtful' || part === 'undated') {
    const rows: LeftOut[] = part === 'doubtful' ? d.doubtful_receivables_excluded : d.unscheduled;
    return <><Big>{text(addUp(rows.map((r) => r.amount)))}</Big>
      <Small>{part === 'doubtful' ? tl('More than 90 days late, so not counted on.', 'Con más de 90 días de atraso, así que no se cuenta con ellas.') : tl('QuickBooks has no date for these, so they are in no week.', 'QuickBooks no tiene fecha para estas, así que no están en ninguna semana.')}</Small>
      <List empty={tl('Nothing here.', 'Nada aquí.')} items={rows.map((r) => ({ id: r.type + r.id, name: r.name || tl('No name', 'Sin nombre'), amount: text(r.amount), go: go(r.type, r.id),
        note: [{ invoice: tl('Invoice', 'Factura de cliente'), bill: tl('Bill', 'Factura de proveedor') }[r.type] ?? tl('Purchase order', 'Orden de compra'), r.days_overdue ? late(r.days_overdue) : ''].filter(Boolean).join(' · ') }))} /></>;
  }
  if (part === 'later') {
    const rows = d.entries.filter(isLater);
    return <><Small>{tl('Expected after these 13 weeks.', 'Se espera después de estas 13 semanas.')}</Small>
      <List empty={tl('Nothing here.', 'Nada aquí.')} items={rows.map((e) => ({ id: e.type + e.id, name: named(e), note: due(lang, e.due_date), amount: `${e.type === 'invoice' ? '' : '−'}${text(e.balance)}`, go: go(e.type, e.id, e.party_id) }))} /></>;
  }
  const other: [string, string, number][] = [['doubtful', tl('Left out: very late invoices', 'No incluido: facturas muy vencidas'), d.doubtful_receivables_excluded.length],
    ['undated', tl('Left out: no date', 'No incluido: sin fecha'), d.unscheduled.length], ['later', tl('After these 13 weeks', 'Después de estas 13 semanas'), d.entries.filter(isLater).length]];
  return <>
    <Big>{d.opening_cash == null ? '—' : text(d.opening_cash)}</Big>
    <button type="button" className={`${linkButton} min-h-9 text-sm`} onClick={() => open(at(place, { kind: 'part', key: 'bank' }))}>{tl('In the bank today. See the accounts', 'En el banco hoy. Ver las cuentas')}</button>
    <List empty={tl('The forecast could not be made without a bank balance.', 'No se pudo hacer el pronóstico sin un saldo bancario.')} items={d.weeks.map((w) => ({ id: String(w.week), name: tl(`Week of ${formatDate(lang, w.week_start)}`, `Semana del ${formatDate(lang, w.week_start)}`), amount: text(w.closing), bad: w.below_threshold,
      note: tl(`${text(w.collections)} in, ${text(addUp([w.bills, w.purchase_orders]))} out`, `${text(w.collections)} entran, ${text(addUp([w.bills, w.purchase_orders]))} salen`), go: () => open(at(place, { kind: 'week', key: String(w.week) })) }))} />
    {other.some(([, , n]) => n > 0) && <List empty="" items={other.filter(([, , n]) => n > 0).map(([id, name, n]) => ({ id, name, note: '', amount: String(n), go: () => open(at(place, { kind: 'part', key: id })) }))} />}
  </>;
}

/** The same group in the sales panel. Blank names there have no key. */
const asSales = (s: MoneyStep): Step => ({ brand: { kind: 'brand', key: s.key === 'Unbranded' ? '' : s.key }, sku: { kind: 'item', key: s.key }, account: { kind: 'account', key: s.key },
  rep: { kind: 'rep', key: s.key === 'Unassigned' ? '' : `name=${s.key}` }, territory: { kind: 'state', key: s.key === 'Unknown territory' ? '' : s.key.slice(0, 2).toUpperCase() } } as Record<string, Step>)[s.kind];

function Margin({ d, place, open, lang }: Level<MarginData>) {
  const { hasPermission } = useAuth();
  const { open: sales } = useDig();
  const text = (v: string) => moneyText(v, d.currency, lang);
  const by = marginBy(place), left = MARGIN_KINDS.filter((k) => !place.steps.some((s) => s.kind === k));
  const percent = (v: string | null) => (v == null ? tl('cost not known', 'costo desconocido') : tl(`${v}% margin`, `${v}% de margen`));
  const t = d.totals;
  return <>
    <Big>{t.gross_margin_pct == null ? '—' : `${t.gross_margin_pct}%`}</Big>
    <Facts rows={[[tl('Margin', 'Margen'), text(t.gross_margin)], [tl('Sales', 'Ventas'), text(t.net_revenue)], [tl('Cost known for', 'Costo conocido en'), t.cost_coverage_pct == null ? '—' : tl(`${t.cost_coverage_pct}% of sales`, `${t.cost_coverage_pct}% de las ventas`)]]} />
    {left.length > 0 && <Chips options={left.map((k) => [k, marginName(k)])} value={by} pick={(k) => open({ ...place, by: k })} />}
    {left.length > 0 && <List key={by + place.steps.length} empty={tl('No sales here in these dates.', 'No hay ventas aquí en estas fechas.')} items={d.rows.map((r) => ({ id: r.key, name: r.label, amount: text(r.gross_margin), bad: r.gross_margin.startsWith('-'),
      note: [percent(r.gross_margin_pct), tl(`${text(r.net_revenue)} in sales`, `${text(r.net_revenue)} en ventas`)].join(' · '), go: () => open({ ...place, by: undefined, steps: [...place.steps, { kind: by, key: r.key }] }) }))} />}
    {hasPermission('view_all') && <button type="button" className={`${linkButton} min-h-9 text-sm`} onClick={() => sales({ start: place.start!, end: place.end!, by: 'document', steps: place.steps.map(asSales) })}>{tl('See the sales, one by one', 'Ver las ventas, una por una')}</button>}
    <Small>{tl('Margin is sales minus today’s product cost in QuickBooks. Sales without a known cost are not in it. Margin counts invoices and credits; the sales list also counts sales receipts and discounts, so it can add up differently.', 'El margen es ventas menos el costo actual del producto en QuickBooks. No incluye ventas sin costo conocido. El margen cuenta facturas y créditos; la lista de ventas también cuenta recibos de venta y descuentos, así que puede sumar distinto.')}</Small>
  </>;
}

const Gone = () => <p role="status" className="rounded-xl border border-slate-200 bg-white p-4 text-sm text-slate-600">{tl('This is no longer open in QuickBooks. It may have been paid.', 'Esto ya no está abierto en QuickBooks. Puede que se haya pagado.')}</p>;

const LEFT_OUT = ['bills_skipped_invalid', 'bill_rows_skipped', 'foreign_currency_bills_excluded', 'invoice_rows_skipped', 'foreign_currency_invoices_excluded', 'foreign_currency_documents_excluded', 'foreign_currency_credit_memos_excluded',
  'lines_skipped_invalid', 'bank_accounts_excluded', 'purchase_orders_not_read', 'purchase_order_rows_skipped'];

function stepName(data: MoneyData | null, place: MoneyPlace, s: MoneyStep, lang: Lang): string {
  if (!data || !data.currency) return '…';
  if (place.view === 'owed') { const row = (data as OwedData).invoices.find((i) => (s.kind === 'customer' ? i.customer_id : i.id) === s.key); return row ? (s.kind === 'customer' ? row.customer_name : invoiceName(row.number)) : '—'; }
  if (place.view === 'bills') { const row = (data as BillsData).bills.find((b) => (s.kind === 'vendor' ? b.vendor_id : b.source_bill_id) === s.key); return row ? (s.kind === 'vendor' ? row.vendor_name : billName(row.doc_number)) : '—'; }
  if (place.view === 'cash') {
    if (s.kind === 'week') { const w = (data as CashData).weeks.find((x) => String(x.week) === s.key); return w ? tl(`Week of ${formatDate(lang, w.week_start)}`, `Semana del ${formatDate(lang, w.week_start)}`) : '—'; }
    if (s.kind === 'order') return orderName((data as CashData).entries.find((e) => e.type === 'purchase_order' && e.id === s.key)?.number ?? null);
    return ({ bank: tl('Bank accounts', 'Cuentas bancarias'), doubtful: tl('Very late invoices', 'Facturas muy vencidas'), undated: tl('No date', 'Sin fecha'), later: tl('Later', 'Después') } as Record<string, string>)[s.key] ?? '—';
  }
  return (data as MarginData).within?.find((w) => w.dimension === s.kind && w.key === s.key)?.label ?? s.key;
}

/** Opens over whatever screen is showing. The server checks what each role may see. */
export function MoneyPanel() {
  const { lang } = useT();
  const { place, open, close } = useMoney();
  const [got, setGot] = useState<{ path: string; data: MoneyData } | null>(null);
  const [problem, setProblem] = useState<'connect' | 'error' | 'role' | null>(null);
  const [round, setRound] = useState(0);
  const path = place ? moneyPath(place) : '';
  useEffect(() => {
    if (!place) return undefined;
    let active = true;
    setProblem(null);
    readMoneyData(place, round > 0).then((data) => { if (active) setGot({ path, data }); })
      .catch((e) => { if (active) setProblem(isQuickBooksNotConnected(e) ? 'connect' : (e as { status?: number } | null)?.status === 403 ? 'role' : 'error'); });
    return () => { active = false; };
    // The path holds everything that is read; the rest of the place is only what is open.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, round]);
  const data = got && got.path === path ? got.data : null;
  const noCurrency = data !== null && !data.currency;
  // "Late" or "money in" is a filter on the level, not a level of its own.
  const levels = (place?.steps ?? []).map((s, i) => ({ s, i })).filter(({ s }) => s.kind !== 'show' && !(s.kind === 'part' && key(place!, 'week')));
  const body = () => {
    if (!place) return null;
    if (problem === 'role') return <p role="alert" className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">{tl('This is not part of your role. Ask the owner if you need it.', 'Esto no es parte de su puesto. Pida acceso al dueño si lo necesita.')}</p>;
    if (!data) return <p role="status" className="text-sm text-slate-600">{tl('Reading this from QuickBooks…', 'Leyendo esto de QuickBooks…')}</p>;
    if (noCurrency) return <p role="status" className="text-sm text-slate-600">{tl('Ask the owner to set the company currency to see amounts.', 'Pida al dueño que configure la moneda de la empresa para ver los montos.')}</p>;
    const level = { place, open, lang };
    return <>
      {(data.exceptions ?? []).some((e) => LEFT_OUT.includes(e)) && <p role="status" className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">{tl('Some QuickBooks records could not be included, so the real amounts may be different.', 'Algunos registros de QuickBooks no se pudieron incluir, así que los montos reales pueden ser distintos.')}</p>}
      {place.view === 'owed' ? <Owed d={data as OwedData} {...level} /> : place.view === 'bills' ? <Bills d={data as BillsData} {...level} />
        : place.view === 'cash' ? <Cash d={data as CashData} {...level} /> : <Margin d={data as MarginData} {...level} />}
      <Small>{tl('From QuickBooks, not reconciled. Nothing can be paid or changed here.', 'Según QuickBooks, sin conciliar. Aquí no se paga ni se cambia nada.')}</Small>
    </>;
  };
  return <SidePanel name={tl('Finance details', 'Detalle de finanzas')} shown={place !== null} at={levels.map(({ s }) => `${s.kind}=${s.key}`).join('~')} onClose={close}
    problem={problem === 'role' ? null : problem} retry={() => setRound((n) => n + 1)}
    failed={tl('This could not be read. It does not mean it is zero.', 'Esto no se pudo leer. No significa que sea cero.')}
    note={!place ? '' : place.view === 'margin' ? datesText({ start: place.start!, end: place.end! }, lang) : data?.as_of ? tl(`As of ${formatDate(lang, data.as_of)}`, `Al ${formatDate(lang, data.as_of)}`) : ''}
    crumbs={place ? [{ text: viewName(place.view), open: () => open({ ...place, by: undefined, steps: place.steps.filter((s) => s.kind === 'show') }) },
      ...levels.map(({ s, i }) => ({ text: stepName(data, place, s, lang), open: () => open({ ...place, by: undefined, steps: place.steps.slice(0, i + 1) }) }))] : []}>
    {body()}
  </SidePanel>;
}
