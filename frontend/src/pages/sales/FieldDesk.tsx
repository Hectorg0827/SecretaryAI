import { useEffect, useState } from 'react';
import { ArrowLeft, ChevronRight, Mail, MapPin, Phone, Search } from 'lucide-react';
import { api } from '../../lib/api';
import { currentLang, localeFor, tl, useT } from '../../lib/i18n';
import { ConnectQuickBooks } from '../../components/ui/ConnectQuickBooks';
import { isQuickBooksNotConnected } from '../../lib/quickbooks';
import { VisitWorkspace } from './VisitWorkspace';
import { Prospecting, PlacementOpportunities } from './Prospecting';
import { TeamPerformance } from './TeamPerformance';
import { Goals } from './Goals';
import { PeriodPicker } from '../../components/ui/PeriodPicker';
import { PAST, periodTitle, usePeriod, type PeriodId } from '../../lib/period';
import { Bars, byMonth, MonthChart } from './fieldCharts';
import { Button, buttonClass, card, field, Pill, Section, Tile, type Tone } from './fieldUi';

const errText = (e: unknown) => (e instanceof Error ? e.message : tl('Something went wrong; nothing was changed.', 'Algo salió mal; no se cambió nada.'));

type Product = {
  invoice: string;
  sku: string;
  name: string;
  last: string;
  previous: number | null;
  ytd: number | null;
};
type Line = {
  sku: string;
  name: string;
  quantity: string | null;
  price: string | null;
  amount: string | null;
  supplier: string | null;
  product: string | null;
  package: string | null;
  image: string | null;
  units_per_case?: number | null;
};
type Invoice = {
  id: string;
  number: string | null;
  customer: string;
  invoice_date: string;
  due_date: string | null;
  total_amount: number;
  balance_due: number | null;
  lines: Line[];
  line_items_observed: boolean;
};
type Account = {
  id: string;
  name: string;
  phone: string;
  email: string;
  balance: number | null;
  rep: string;
  mine: boolean;
  permit: string;
  expiry: string;
  days: number | null;
  license_type: string;
  license_state?: "NY" | "NJ";
  products: Product[];
  partial: boolean;
};
type Desk = {
  team_performance?: boolean;
  prospecting_enabled?: boolean;
  older: Invoice[];
  complete: boolean;
  accounts: Account[];
  invoices: Invoice[];
  today: string;
  owner: boolean;
  sets_goals?: boolean;
  staff: Record<string, string>;
  paths: Record<string, string[]>;
};
type Stop = {
  category: string;
  permit: string;
  name: string;
  address: string;
  assigned: string;
  linked: boolean;
  account: string;
  leg: number;
};
type Area = { stops: Stop[]; route: Stop[]; truncated: boolean };
type Visit = {
  id?: string;
  created_at: string;
  data: { notes: string; follow_up?: string; follow_up_done?: string | null; counts: { sku: string; stock?: number | null; order?: number | null; shelf_units?: number | null; backroom_units?: number | null; display_units?: number | null }[] };
};
const yearStart = (today: string) => new Date(Date.parse(today) - 365 * 86400000).toISOString().slice(0, 10);
const cash = (v: number | null) =>
  v == null ? tl('Unknown', 'Desconocido') : v.toLocaleString('en-US', { style: 'currency', currency: 'USD' });
const day = (iso: string) =>
  new Date(iso + 'T12:00:00Z').toLocaleDateString(localeFor(currentLang()), { timeZone: 'UTC', month: 'short', day: 'numeric', year: 'numeric' });
// Whole cents, so totals are exact.
const add = (values: (number | null)[]) => values.reduce<number>((s, v) => s + Math.round((v ?? 0) * 100), 0) / 100;
const daysLate = (i: Invoice, today: string) =>
  i.due_date ? Math.round((Date.parse(today) - Date.parse(i.due_date)) / 86400000) : null;
const isLate = (i: Invoice, today: string) => (i.balance_due ?? 0) > 0 && (daysLate(i, today) ?? 0) > 0;
const lineAmount = (l: Line) => (l.amount == null ? null : Number(l.amount));

const BLUE = '#2457e6', AMBER = '#c98500', RED = '#c22b2b', GRAY = '#64748b';
// Each unpaid invoice lands in exactly one of these.
const BUCKETS: { id: string; color: string; has: (late: number | null) => boolean }[] = [
  { id: 'Due later', color: BLUE, has: (n) => n !== null && n < -7 },
  { id: 'Due within 7 days', color: BLUE, has: (n) => n !== null && n >= -7 && n <= 0 },
  { id: '1–30 days late', color: AMBER, has: (n) => n !== null && n > 0 && n <= 30 },
  { id: '31–60 days late', color: AMBER, has: (n) => n !== null && n > 30 && n <= 60 },
  { id: 'Over 60 days late', color: RED, has: (n) => n !== null && n > 60 },
  { id: 'No due date', color: GRAY, has: (n) => n === null },
];
/** This page reads 365 days of invoices, so it offers only periods that fit in them. */
const FIELD_PERIODS: PeriodId[] = PAST.filter((id) => id !== 'last_year');

const TABS = ['Overview', 'Performance', 'Customers', 'Money owed', 'Licenses', 'Products', 'Nearby', 'Prospecting'] as const;
const SHOWN: Record<string, string> = {
  Overview: 'Resumen', Performance: 'Desempeño', Customers: 'Clientes', 'Money owed': 'Por cobrar', Licenses: 'Licencias', Products: 'Productos', Nearby: 'Cerca', Prospecting: 'Prospectos', Goals: 'Metas', Team: 'Equipo',
  'Due later': 'Vence después', 'Due within 7 days': 'Vence en 7 días', '1–30 days late': '1–30 días tarde', '31–60 days late': '31–60 días tarde', 'Over 60 days late': 'Más de 60 días tarde',
  'No due date': 'Sin fecha de vencimiento', 'Past due': 'Vencido', Rep: 'Vendedor', Supervisor: 'Supervisor', 'District manager': 'Gerente de distrito', Supplier: 'Proveedor', Product: 'Producto', Size: 'Tamaño',
};
/** The names above stay the internal keys; this is only what is written on the screen. */
const named = (key: string) => tl(key, SHOWN[key] ?? key);
type Mode = (typeof TABS)[number] | 'Goals' | 'Team';

function licenseState(a: Account): { tone: Tone; text: string } {
  if (!a.permit) return { tone: 'neutral', text: tl('License not linked', 'Licencia no vinculada') };
  if (a.days == null) return { tone: 'warn', text: tl('License: check status', 'Licencia: revise el estado') };
  if (a.days < 0) return { tone: 'bad', text: tl('License date passed: check renewal', 'Licencia vencida: revise la renovación') };
  if (a.days <= 30) return { tone: 'warn', text: a.days === 0 ? tl('License expires today', 'La licencia vence hoy') : tl(`License expires in ${a.days} days`, `La licencia vence en ${a.days} días`) };
  return { tone: 'good', text: tl(`License to ${day(a.expiry)}`, `Licencia hasta ${day(a.expiry)}`) };
}

function Customer({ a, rep, owed, late, onOpen }: { a: Account; rep: string; owed?: number; late: number; onOpen: () => void }) {
  const license = licenseState(a);
  return (
    <button type="button" onClick={onOpen}
      className="flex w-full items-center gap-3 rounded-xl border border-slate-200 bg-white p-4 text-left shadow-sm transition hover:border-blue-300 hover:shadow-md focus-visible:outline-2 focus-visible:outline-blue-600">
      <span className="min-w-0 flex-1">
        <span className="block font-semibold text-slate-900">{a.name}</span>
        <span className="block text-xs text-slate-600">{rep}</span>
        <span className="mt-2 flex flex-wrap gap-1.5">
          {late > 0 && <Pill tone="bad">{cash(late)} {tl('past due', 'vencido')}</Pill>}
          <Pill tone={license.tone}>{license.text}</Pill>
        </span>
      </span>
      <span className="shrink-0 text-right">
        <span className="block text-xs text-slate-600">{owed === undefined ? tl('Balance', 'Saldo') : tl('Unpaid', 'Sin pagar')}</span>
        <span className="block font-semibold tabular-nums text-slate-900">{cash(owed ?? a.balance)}</span>
      </span>
      <ChevronRight size={18} aria-hidden="true" className="shrink-0 text-slate-500" />
    </button>
  );
}

function startAt(asked: string | null): { mode: Mode; bucket: string } {
  if (asked === 'due' || asked === 'late') return { mode: 'Money owed', bucket: asked === 'due' ? 'Due within 7 days' : 'Past due' };
  return { mode: TABS.find((x) => x.toLowerCase() === asked) ?? 'Overview', bucket: 'All' };
}

/** `view` and `customer` come from the address, so Home and the phone menu can open one place directly. */
export function FieldDesk({ view: asked = null, customer = null }: { view?: string | null; customer?: string | null }) {
  const { lang } = useT();
  const [d, set] = useState<Desk>();
  const [error, fail] = useState('');
  const [connect, needConnect] = useState(false);
  const first = startAt(asked);
  const [id, open] = useState(customer ?? '');
  const [q, search] = useState('');
  const [requestedMode, view] = useState<Mode>(first.mode);
  const [path, drill] = useState<string[]>([]);
  const [bucket, choose] = useState(first.bucket);
  const [rep, filter] = useState('');
  const [area, locate] = useState<Area>();
  const [period, setPeriod] = usePeriod('last_12m', FIELD_PERIODS);
  const [finding, find] = useState(false);
  const load = () =>
    api
      .get<Desk>('/api/field/desk')
      .then(set)
      .catch((e) => (isQuickBooksNotConnected(e) ? needConnect(true) : fail(errText(e))));
  useEffect(() => {
    void load();
  }, []);
  // The phone menu changes the address while this page is open: move there without reading everything again.
  useEffect(() => {
    const next = startAt(asked);
    open(customer ?? ''); view(next.mode); choose(next.bucket); drill([]);
  }, [asked, customer]);
  const save = async (data: unknown) => {
    fail('');
    try {
      await api.post('/api/field/settings', data);
    } catch (e) {
      return fail(errText(e));
    }
    await load();
  };
  const alert = error && <p role="alert" className="rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">{error}</p>;
  if (connect) return <ConnectQuickBooks />;
  if (!d) {
    return alert ? (
      <div className="space-y-3">{alert}<Button onClick={() => { fail(''); void load(); }}>{tl('Try again', 'Intentar de nuevo')}</Button></div>
    ) : (
      <div role="status" className="space-y-4">
        <span className="text-sm text-slate-600">{tl('Reading your customers and invoices…', 'Leyendo sus clientes y facturas…')}</span>
        <div aria-hidden="true" className="grid animate-pulse gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {[0, 1, 2, 3].map((n) => <div key={n} className="h-28 rounded-xl bg-slate-200" />)}
        </div>
      </div>
    );
  }

  const tabs = TABS.filter(t => t === 'Performance' ? d.team_performance === true : d.prospecting_enabled === true || (t !== 'Prospecting' && t !== 'Nearby'));
  const mode = requestedMode === 'Performance' && !d.team_performance ? 'Overview' : !d.prospecting_enabled && (requestedMode === 'Prospecting' || requestedMode === 'Nearby') ? 'Overview' : requestedMode;
  const selected = d.accounts.find((a) => a.id === id);
  // One filter row: everything below it uses the same customers.
  const accounts = d.accounts.filter((a) => (!rep || a.rep === rep) && a.name.toLowerCase().includes(q.trim().toLowerCase()));
  const shown = new Map(accounts.map((a) => [a.id, a]));
  const yearBilled = d.invoices.filter((i) => shown.has(i.customer));
  const billed = period.id === 'last_12m' ? yearBilled : yearBilled.filter((i) => i.invoice_date >= period.start && i.invoice_date <= period.end);
  const when = period.id === 'last_12m' ? tl('in the last 365 days', 'en los últimos 365 días') : periodTitle(period, lang);
  const unpaid = [...d.invoices, ...d.older].filter((i) => (i.balance_due ?? 0) > 0 && shown.has(i.customer));
  const late = unpaid.filter((i) => isLate(i, d.today));
  const inBucket = unpaid.filter((i) =>
    bucket === 'All' || (bucket === 'Past due' ? isLate(i, d.today) : BUCKETS.find((b) => b.id === bucket)?.has(daysLate(i, d.today))));
  const perCustomer = (rows: Invoice[], value: (i: Invoice) => number | null) => {
    const cents = new Map<string, number>();
    rows.forEach((i) => cents.set(i.customer, (cents.get(i.customer) ?? 0) + Math.round((value(i) ?? 0) * 100)));
    return [...cents].map(([key, c]) => ({ key, label: shown.get(key)!.name, value: c / 100 }))
      .filter((r) => r.value > 0).sort((a, b) => b.value - a.value || a.label.localeCompare(b.label));
  };
  const lateBy = new Map(perCustomer(late, (i) => i.balance_due).map((r) => [r.key, r.value]));
  const renew = accounts.filter((a) => a.days != null && a.days <= 30).sort((a, b) => a.days! - b.days!);
  const linked = accounts.filter((a) => a.permit).length;
  const months = byMonth(yearBilled, d.today);
  const repName = (a: Account) => d.staff[a.rep] || tl('No rep assigned', 'Sin vendedor');
  const go = (m: Mode, b = 'All') => { view(m); drill([]); choose(b); };

  const keys = ['supplier', 'product', 'package'] as const;
  const nameOf = (l: Line, k: number) => l[keys[k]] || (k === 2 ? l.name : tl('Not sorted yet', 'Sin clasificar'));
  const matches = (l: Line) => path.every((v, k) => nameOf(l, k) === v);
  const lines = billed.flatMap((i) => i.lines.filter(matches).map((l) => ({ i, l })));
  const groups = new Map<string, number>();
  lines.forEach(({ i, l }) => {
    const key = path.length < 3 ? nameOf(l, path.length) : i.customer;
    groups.set(key, (groups.get(key) ?? 0) + Math.round((lineAmount(l) ?? 0) * 100));
  });
  const productBars = [...groups].map(([key, c]) => ({ key, label: path.length < 3 ? key : shown.get(key)!.name, value: c / 100 }))
    .sort((a, b) => b.value - a.value || a.label.localeCompare(b.label));

  function nearby() {
    fail('');
    locate(undefined);
    if (!navigator.geolocation) return fail(tl('Location unavailable.', 'Ubicación no disponible.'));
    find(true);
    navigator.geolocation.getCurrentPosition(
      (p) => {
        const lat = p.coords.latitude.toFixed(3),
          lon = p.coords.longitude.toFixed(3);
        api
          .get<Area>('/api/field/nearby?lat=' + lat + '&lon=' + lon)
          .then(locate)
          .catch((e) => fail(errText(e)))
          .finally(() => find(false));
      },
      () => { find(false); fail(tl('Location permission is required for Nearby.', 'Permita el acceso a su ubicación para ver lo que está cerca.')); },
    );
  }

  if (selected) {
    return (
      <div className="space-y-4 text-sm text-slate-800">
        {alert}
        <Profile key={id} a={selected} d={d} back={() => open('')} save={save} />
      </div>
    );
  }
  const list = (rows: Account[], owed?: Map<string, number>) => (rows.length === 0
    ? <p className={`${card} text-center text-slate-600`}>{tl('No matching customers.', 'Ningún cliente coincide.')}</p>
    : <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
      {rows.map((a) => <Customer key={a.id} a={a} rep={repName(a)} owed={owed?.get(a.id)} late={lateBy.get(a.id) ?? 0} onOpen={() => open(a.id)} />)}
    </div>);
  const partial = !d.complete && <p className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-amber-900">{tl('Older unpaid invoices could not be read. These totals cover the last 365 days only.', 'No se pudieron leer las facturas sin pagar más antiguas. Estos totales cubren solo los últimos 365 días.')}</p>;

  return (
    <div className="space-y-4 text-sm text-slate-800">
      {alert}
      <div role="group" aria-label={tl('Field sales views', 'Vistas de ventas de campo')} className="flex gap-1 overflow-x-auto rounded-xl bg-slate-200/70 p-1 sm:inline-flex sm:flex-wrap">
        {[...tabs, ...(d.sets_goals ? (['Goals'] as const) : []), ...(d.owner ? (['Team'] as const) : [])].map((m) => (
          <button key={m} type="button" aria-pressed={mode === m} onClick={() => go(m)}
            className={`min-h-9 shrink-0 rounded-lg px-3 text-sm font-medium transition-colors focus-visible:outline-2 focus-visible:outline-blue-600 ${mode === m ? 'bg-white text-blue-700 shadow-sm' : 'text-slate-700 hover:bg-white/60'}`}>
            {named(m)}
          </button>
        ))}
      </div>

      {mode === 'Performance' && d.team_performance && <TeamPerformance openRep={key => { filter(key); search(''); go('Customers'); }} />}
      {mode !== 'Performance' && mode !== 'Team' && mode !== 'Goals' && mode !== 'Nearby' && mode !== 'Prospecting' && (
        <div className="flex flex-wrap gap-2">
          <label className="relative min-w-0 flex-1 sm:max-w-xs">
            <Search size={16} aria-hidden="true" className="pointer-events-none absolute left-3 top-3 text-slate-500" />
            <input className={`${field} w-full pl-9!`} aria-label={tl('Find customer', 'Buscar cliente')} placeholder={tl('Find customer', 'Buscar cliente')} value={q} onChange={(e) => search(e.target.value)} />
          </label>
          {Object.keys(d.staff).length > 1 && (
            <select className={field} aria-label={tl('Filter by rep', 'Filtrar por vendedor')} value={rep} onChange={(e) => filter(e.target.value)}>
              <option value="">{tl('All reps', 'Todos los vendedores')}</option>
              {Object.entries(d.staff).map(([k, n]) => <option key={k} value={k}>{n}</option>)}
            </select>
          )}
        </div>
      )}

      {(mode === 'Overview' || mode === 'Products') && <PeriodPicker value={period} onChange={setPeriod} options={FIELD_PERIODS} earliest={yearStart(d.today)} />}
      {(mode === 'Overview' || mode === 'Products') && period.start < yearStart(d.today) && <p className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-amber-900">{tl('This page reads the last 365 days, so older invoices are missing here. The Sales report has them.', 'Esta página lee los últimos 365 días, así que aquí faltan facturas más antiguas. El informe de ventas las tiene.')}</p>}
      {mode === 'Overview' && (
        <>
          {partial}
          <div className="grid grid-cols-2 gap-3 sm:gap-4 xl:grid-cols-4">
            {period.id === 'last_12m' || period.id === 'mtd'
              ? <Tile label={tl('Billed this month', 'Facturado este mes')} value={cash(months[11].total)} note={tl(`${cash(months[10].total)} in all of last month`, `${cash(months[10].total)} en todo el mes pasado`)} />
              : <Tile label={tl('Billed', 'Facturado')} value={cash(add(billed.map((i) => i.total_amount)))} note={when} />}
            <Tile label={tl('Unpaid invoices', 'Facturas sin pagar')} value={cash(add(unpaid.map((i) => i.balance_due)))} note={tl(`${unpaid.length} open`, `${unpaid.length} abiertas`)} onClick={() => go('Money owed')} />
            <Tile label={tl('Past due', 'Vencido')} value={cash(add(late.map((i) => i.balance_due)))} tone={late.length ? 'bad' : 'good'}
              note={late.length ? tl(`${lateBy.size} ${lateBy.size === 1 ? 'customer' : 'customers'} to call`, `${lateBy.size} ${lateBy.size === 1 ? 'cliente' : 'clientes'} por llamar`) : tl('Nothing past due', 'Nada vencido')} onClick={() => go('Money owed', 'Past due')} />
            <Tile label={tl('Licenses to renew', 'Licencias por renovar')} value={linked ? String(renew.length) : '—'} tone={linked ? (renew.length ? 'warn' : 'good') : undefined}
              note={linked ? (renew.length ? tl('Within 30 days or passed', 'En 30 días o ya vencidas') : tl('None within 30 days', 'Ninguna en 30 días')) : tl('No licenses linked yet', 'Sin licencias vinculadas')} onClick={() => go('Licenses')} />
          </div>
          <Section title={tl('Billed by month', 'Facturado por mes')} note={tl('Invoices only. Credits and refunds are not taken off.', 'Solo facturas. No se restan créditos ni reembolsos.')}>
            <MonthChart months={months} today={d.today} />
          </Section>
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <Section title={tl('Biggest customers', 'Clientes más grandes')} note={tl(`Billed: ${when}`, `Facturado: ${when}`)}>
              <Bars rows={perCustomer(billed, (i) => i.total_amount).slice(0, 6)} onPick={open} empty={tl('No invoices yet.', 'Todavía no hay facturas.')} />
            </Section>
            <Section title={tl('Call first', 'Llamar primero')} note={tl('Most money past due', 'Los que más deben vencido')}>
              <Bars rows={perCustomer(late, (i) => i.balance_due).slice(0, 6).map((r) => ({ ...r, color: RED }))} onPick={open} empty={tl('Nobody is past due.', 'Nadie está vencido.')} />
            </Section>
          </div>
        </>
      )}

      {mode === 'Customers' && list(accounts)}

      {mode === 'Money owed' && (
        <>
          {partial}
          <Section title={tl('Unpaid invoices by due date', 'Facturas sin pagar por fecha de vencimiento')} note={tl('Press a row to see those customers. Credits are not included.', 'Toque una fila para ver esos clientes. No incluye créditos.')}
            actions={bucket !== 'All' && <Button kind="quiet" onClick={() => choose('All')}>{tl('Show all', 'Ver todo')}</Button>}>
            <Bars picked={bucket} onPick={(b) => choose(b === bucket ? 'All' : b)} empty=""
              rows={BUCKETS.map((b) => {
                const rows = unpaid.filter((i) => b.has(daysLate(i, d.today)));
                return { key: b.id, label: named(b.id), value: add(rows.map((i) => i.balance_due)), note: `${rows.length} ${rows.length === 1 ? tl('invoice', 'factura') : tl('invoices', 'facturas')}`, color: b.color };
              }).filter((r) => r.key !== 'No due date' || r.value > 0)} />
          </Section>
          <h2 className="text-base font-semibold text-slate-900">{bucket === 'All' ? tl('Everyone with unpaid invoices', 'Todos los que tienen facturas sin pagar') : named(bucket)}</h2>
          {(() => {
            const owed = perCustomer(inBucket, (i) => i.balance_due);
            return list(owed.map((r) => shown.get(r.key)!), new Map(owed.map((r) => [r.key, r.value])));
          })()}
        </>
      )}

      {mode === 'Licenses' && (
        <>
          <p className="text-slate-600">{tl(`${linked} of ${accounts.length} customers have a license linked. These expire within 30 days or have passed.`, `${linked} de ${accounts.length} clientes tienen una licencia vinculada. Estas vencen en 30 días o ya vencieron.`)}</p>
          {renew.length ? list(renew) : <p className={`${card} text-center text-slate-600`}>{linked ? tl('Nothing to renew in the next 30 days.', 'Nada por renovar en los próximos 30 días.') : tl('No licenses linked yet.', 'Todavía no hay licencias vinculadas.') + (d.owner ? tl(' Open a customer to link one.', ' Abra un cliente para vincular una.') : tl(' The owner can link them.', ' El dueño puede vincularlas.'))}</p>}
        </>
      )}

      {mode === 'Products' && (
        <Section title={path.length < 3 ? [tl('Sales by supplier', 'Ventas por proveedor'), tl('Sales by product', 'Ventas por producto'), tl('Sales by size', 'Ventas por tamaño')][path.length] : tl('Customers who bought this', 'Clientes que compraron esto')}
          note={path.length ? path.join(' › ') : tl(`Billed: ${when}. Press a row to look inside.`, `Facturado: ${when}. Toque una fila para ver el detalle.`)}
          actions={path.length > 0 && <Button onClick={() => drill(path.slice(0, -1))}><ArrowLeft size={16} aria-hidden="true" />{tl('Back', 'Atrás')}</Button>}>
          <Bars rows={productBars} onPick={(key) => (path.length < 3 ? drill([...path, key]) : open(key))} empty={tl('No product sales found.', 'No se encontraron ventas de productos.')} />
          {lines.some(({ l }) => l.amount == null) && <p className="mt-3 text-amber-900">{tl('Some invoice lines have no amount, so these totals may be low.', 'Algunas líneas no tienen monto, así que estos totales pueden ser bajos.')}</p>}
          {billed.some((i) => !i.line_items_observed) && <p className="mt-3 text-amber-900">{tl('Some invoices came without product lines and are not counted here.', 'Algunas facturas llegaron sin productos y no se cuentan aquí.')}</p>}
        </Section>
      )}

      {mode === 'Prospecting' && <Prospecting />}

      {mode === 'Nearby' && (
        <>
          <Section title={tl('Licensed businesses near you', 'Negocios con licencia cerca de usted')} note={tl('Within one mile. Your approximate location is shared with NY Open Data for this search.', 'A menos de una milla. Su ubicación aproximada se comparte con NY Open Data para esta búsqueda.')}>
            <Button kind="primary" onClick={nearby} disabled={finding}><MapPin size={16} aria-hidden="true" />{finding ? tl('Searching…', 'Buscando…') : tl('Use my location', 'Usar mi ubicación')}</Button>
            {area?.truncated && <p className="mt-3 text-amber-900">{tl('Only the first 1,000 licenses are shown.', 'Solo se muestran las primeras 1,000 licencias.')}</p>}
          </Section>
          {area && (['route', 'stops'] as const).map((k) => (
            <Section key={k} title={k === 'route' ? tl('Suggested stops', 'Paradas sugeridas') : tl(`All nearby businesses (${area.stops.length})`, `Todos los negocios cercanos (${area.stops.length})`)} note={k === 'route' ? tl('In order, by straight-line distance', 'En orden, por distancia en línea recta') : undefined}>
              {area[k].length === 0 && <p className="text-slate-600">{tl('Nothing found here.', 'No se encontró nada aquí.')}</p>}
              <ul className="divide-y divide-slate-100">
                {area[k].map((s, n) => {
                  const last = d.invoices.find((i) => i.customer === s.account);
                  return (
                    <li key={s.permit} className="flex flex-wrap items-center gap-3 py-3">
                      {k === 'route' && <span aria-hidden="true" className="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-blue-50 text-xs font-semibold text-blue-800">{n + 1}</span>}
                      <span className="min-w-0 flex-1">
                        <span className="block font-semibold text-slate-900">{s.name}</span>
                        <span className="block text-xs text-slate-600">{[s.leg != null && `${s.leg} mi`, s.category, s.address].filter(Boolean).join(' · ')}</span>
                        <span className="mt-1.5 flex flex-wrap gap-1.5">
                          {s.linked ? <Pill tone="info">{s.assigned ? tl(`Customer of ${s.assigned}`, `Cliente de ${s.assigned}`) : tl('Customer', 'Cliente')}</Pill> : <Pill>{tl('Not matched: check first', 'Sin coincidencia: revise primero')}</Pill>}
                          {s.account && <Pill>{last ? tl(`Last billed ${day(last.invoice_date)}`, `Última factura ${day(last.invoice_date)}`) : tl('No invoices in the last year', 'Sin facturas en el último año')}</Pill>}
                        </span>
                      </span>
                      {s.account && <Button onClick={() => open(s.account)}>{tl('Open', 'Abrir')}</Button>}
                    </li>
                  );
                })}
              </ul>
            </Section>
          ))}
        </>
      )}

      {mode === 'Goals' && <Goals />}
      {mode === 'Team' && <Team d={d} save={save} />}
      <p className="text-xs text-slate-600">{tl(`Invoices from the last 365 days, through ${day(d.today)}.`, `Facturas de los últimos 365 días, hasta el ${day(d.today)}.`)}</p>
    </div>
  );
}

/** The newest follow-up that no later visit marked as done. Visits arrive newest first. */
function openFollowUp(visits: Visit[]): { id: string; text: string } | null {
  const closed = visits.map((v) => v.data.follow_up_done);
  const found = visits.find((v) => v.id && v.data.follow_up && !closed.includes(v.id));
  return found ? { id: found.id!, text: found.data.follow_up! } : null;
}

type Save = (data: unknown) => Promise<void>;
function Team({ d, save }: { d: Desk; save: Save }) {
  const [ids, change] = useState(['', '', '']);
  return (
    <Section title={tl('Who reports to whom', 'Quién reporta a quién')} note={tl('Supervisors and district managers see their reps’ customers in Field sales only. All three need a sales rep login.', 'Los supervisores y gerentes de distrito ven los clientes de sus vendedores solo en Ventas de campo. Los tres necesitan un acceso de vendedor.')}>
      <div className="flex flex-wrap gap-2">
        {['Rep', 'Supervisor', 'District manager'].map((label, i) => (
          <select key={label} className={field} aria-label={named(label)} value={ids[i]} onChange={(e) => change(ids.map((v, j) => (i === j ? e.target.value : v)))}>
            <option value="">{named(label)}</option>
            {Object.entries(d.staff).map(([id, n]) => <option key={id} value={id}>{n}</option>)}
          </select>
        ))}
        <Button kind="primary" disabled={ids.includes('')}
          onClick={() => save({ kind: 'team', ref: 'structure', paths: { ...d.paths, [ids[0]]: ids.slice(1) } })}>
          {tl('Save reporting line', 'Guardar línea de reporte')}
        </Button>
      </div>
      <ul className="mt-4 divide-y divide-slate-100">
        {Object.entries(d.paths).map(([id, p]) => (
          <li key={id} className="flex flex-wrap items-center justify-between gap-2 py-2">
            <span>{[id, ...p].map((k) => d.staff[k] || tl('Inactive', 'Inactivo')).join(' → ')}</span>
            <Button kind="quiet" onClick={() => {
              const paths = { ...d.paths };
              delete paths[id];
              void save({ kind: 'team', ref: 'structure', paths });
            }}>
              {tl('Remove', 'Quitar')}
            </Button>
          </li>
        ))}
      </ul>
    </Section>
  );
}

function Profile({ a, d, back, save }: { a: Account; d: Desk; back: () => void; save: Save }) {
  const mine = d.invoices.filter((i) => i.customer === a.id);
  const all = [...mine, ...d.older.filter((i) => i.customer === a.id)];
  const [message, notify] = useState('');
  const [every, showEvery] = useState(false);
  const [visits, show] = useState<Visit[]>([]);
  const [permit, link] = useState(a.permit || '');
  const [licenseMarket, setLicenseMarket] = useState<'NY' | 'NJ'>(a.license_state || 'NY');
  const url = `/api/field/visit/${encodeURIComponent(a.id)}`;
  const refresh = () => api.get<Visit[]>(url).then(show).catch(() => notify(tl('Visit history unavailable.', 'Historial de visitas no disponible.')));
  useEffect(() => { void refresh(); }, [url]);
  const license = licenseState(a);
  const owed = all.filter((i) => isLate(i, d.today));
  const listed = every ? all : all.slice(0, 8);
  const productName = (sku: string) => a.products.find((p) => p.sku === sku)?.name ?? sku;
  return (
    <>
      <Button kind="quiet" onClick={back}><ArrowLeft size={16} aria-hidden="true" />{tl('All customers', 'Todos los clientes')}</Button>
      <section className={card}>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="text-xl font-bold text-slate-900">{a.name}</h2>
            <p className="mt-0.5 text-slate-600">{d.staff[a.rep] || tl('No rep assigned', 'Sin vendedor')}</p>
            <p className="mt-2 flex flex-wrap gap-1.5"><Pill tone={license.tone}>{license.text}</Pill>
              {a.permit && <Pill>{[a.license_type, `No. ${a.permit}`].filter(Boolean).join(' · ')}</Pill>}</p>
          </div>
          <div className="flex flex-wrap gap-2">
            {a.phone && <a className={buttonClass()} href={`tel:${a.phone.replace(/[^\d+]/g, '')}`}><Phone size={16} aria-hidden="true" />{tl('Call', 'Llamar')}</a>}
            {a.email && <a className={buttonClass()} href={`mailto:${a.email}`}><Mail size={16} aria-hidden="true" />{tl('Email', 'Correo')}</a>}
          </div>
        </div>
        {d.owner && (
          <div className="mt-4 flex flex-wrap gap-2 border-t border-slate-100 pt-4">
            <select className={field} aria-label={tl('License state', 'Estado de la licencia')} value={licenseMarket} onChange={e => setLicenseMarket(e.target.value === 'NJ' ? 'NJ' : 'NY')}><option value="NY">{tl('New York', 'Nueva York')}</option><option value="NJ">{tl('New Jersey', 'Nueva Jersey')}</option></select>
            <input className={field} aria-label={tl('State license ID', 'Número de licencia estatal')} placeholder={tl('License ID', 'Número de licencia')} value={permit} onChange={(e) => link(e.target.value)} />
            <Button onClick={() => save({ kind: 'license', ref: a.id, permit, license_state: licenseMarket })}>{tl('Link license', 'Vincular licencia')}</Button>
          </div>
        )}
      </section>

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 sm:gap-4">
        <Tile label={tl('Balance', 'Saldo')} value={cash(a.balance)} />
        <Tile label={d.complete ? tl('Past due', 'Vencido') : tl('Past due, last 365 days', 'Vencido, últimos 365 días')} value={cash(add(owed.map((i) => i.balance_due)))} tone={owed.length ? 'bad' : 'good'}
          note={owed.length ? `${owed.length} ${owed.length === 1 ? tl('invoice', 'factura') : tl('invoices', 'facturas')}` : tl('Nothing past due', 'Nada vencido')} />
        <Tile label={tl('Last invoice', 'Última factura')} value={mine[0] ? day(mine[0].invoice_date) : '—'} note={mine[0] ? cash(mine[0].total_amount) : tl('None in the last year', 'Ninguna en el último año')} />
      </div>
      {all.some((i) => i.balance_due == null || (!i.due_date && i.balance_due > 0)) && (
        <p className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-amber-900">{tl('Some balances or due dates are missing, so past due may be higher.', 'Faltan algunos saldos o fechas, así que lo vencido puede ser mayor.')}</p>
      )}

      {d.prospecting_enabled === true && a.mine && <PlacementOpportunities accountId={a.id} accountName={a.name} />}
      {a.mine ? <VisitWorkspace accountId={a.id} accountName={a.name} history={a.products} onSaved={refresh}
        followUp={openFollowUp(visits)} lastOrder={mine.find((i) => i.lines.length > 0)?.lines ?? []}/> : <>
      <Section title={tl('Usual products', 'Productos habituales')} note={tl('What this customer buys', 'Lo que compra este cliente')}>
        {a.partial && <p className="mb-3 text-amber-900">{tl('Some invoices came without product lines, so quantities may be low.', 'Algunas facturas llegaron sin productos, así que las cantidades pueden ser bajas.')}</p>}
        {a.products.length === 0 && <p className="text-slate-600">{tl('No products bought in the last year.', 'No compró productos en el último año.')}</p>}
        <ul className="divide-y divide-slate-100">
          {a.products.map((p) => {
            const l = all.find((i) => i.id === p.invoice)?.lines.find((x) => x.sku === p.sku);
            return (
              <li key={p.sku} className="py-3">
                <div className="flex flex-wrap items-center justify-between gap-3">
                  <div className="flex min-w-0 items-center gap-3">
                    {l?.image && <img loading="lazy" src={l.image} alt="" width="48" height="64" />}
                    <div>
                      <span className="block font-semibold text-slate-900">{p.name}{l?.package && <span className="ml-2 font-normal text-slate-600">{l.package}</span>}</span>
                      <span className="block text-xs text-slate-600">{tl(`Last bought ${p.previous ?? 'an unknown amount'} on ${day(p.last)} · ${p.ytd ?? tl('Unknown', 'Desconocido')} this year`, `Última compra: ${p.previous ?? 'cantidad desconocida'} el ${day(p.last)} · ${p.ytd ?? 'Desconocido'} este año`)}</span>
                    </div>
                  </div>

                </div>
                {d.owner && (
                  <details className="mt-2">
                    <summary className="cursor-pointer text-xs font-medium text-blue-700">{tl('Sort this product', 'Clasificar este producto')}</summary>
                    <form
                      className="mt-2 flex flex-wrap gap-2"
                      onSubmit={(e) => {
                        e.preventDefault();
                        const f = new FormData(e.currentTarget);
                        void save({
                          kind: 'product',
                          ref: p.sku,
                          supplier: f.get('supplier'),
                          product: f.get('product'),
                          package: f.get('package'),
                          image: String(f.get('image') || ''),
                          units_per_case: f.get('units_per_case') ? Number(f.get('units_per_case')) : null,
                        });
                      }}
                    >
                      {([['supplier', 'Supplier'], ['product', 'Product'], ['package', 'Size']] as const).map(([k, label]) => (
                        <input key={k} className={field} name={k} aria-label={named(label)} placeholder={named(label)} defaultValue={l?.[k] || ''} />
                      ))}
                      <label className="text-xs">{tl('Units per case', 'Unidades por caja')}<input className={field+' block'} type="number" min={1} max={1000} name="units_per_case" defaultValue={l?.units_per_case??''}/></label>
                      <label className="text-xs">{tl('Product image path', 'Ruta de la foto')}<input className={field+' block'} name="image" placeholder="/products/product.png" defaultValue={l?.image??''}/></label>
                      <button type="submit" className={buttonClass()}>{tl('Save product', 'Guardar producto')}</button>
                    </form>
                  </details>
                )}
              </li>
            );
          })}
        </ul>
      </Section>
      </>}
      {message && <p role="status" className="text-sm text-muted">{message}</p>}
      <Section title={tl('Billed by month', 'Facturado por mes')} note={tl('Invoices only. Credits and refunds are not taken off.', 'Solo facturas. No se restan créditos ni reembolsos.')}>
        <MonthChart months={byMonth(mine, d.today)} today={d.today} />
      </Section>

      <Section title={tl('Invoices', 'Facturas')} note={tl('Last 365 days, and any older ones still unpaid', 'Últimos 365 días y las más antiguas sin pagar')}>
        {all.length === 0 && <p className="text-slate-600">{tl('No invoices.', 'Sin facturas.')}</p>}
        <div className="divide-y divide-slate-100">
          {listed.map((i) => {
            const n = daysLate(i, d.today);
            const [tone, text]: [Tone, string] = i.balance_due == null ? ['neutral', tl('Balance unknown', 'Saldo desconocido')]
              : i.balance_due <= 0 ? ['good', tl('Paid', 'Pagada')]
                : n == null ? ['neutral', tl(`${cash(i.balance_due)} open, no due date`, `${cash(i.balance_due)} abierta, sin fecha`)]
                  : n > 0 ? ['bad', tl(`${cash(i.balance_due)} · ${n} ${n === 1 ? 'day' : 'days'} late`, `${cash(i.balance_due)} · ${n} ${n === 1 ? 'día' : 'días'} tarde`)]
                    : ['info', tl(`${cash(i.balance_due)} due ${day(i.due_date!)}`, `${cash(i.balance_due)} vence el ${day(i.due_date!)}`)];
            return (
              <details key={i.id} className="py-3">
                <summary className="cursor-pointer">
                  <span className="inline-flex w-[calc(100%-1.5rem)] flex-wrap items-center justify-between gap-2 align-middle">
                    <span><b className="font-semibold text-slate-900">#{i.number || i.id}</b> <span className="text-slate-600">{day(i.invoice_date)}</span></span>
                    <span className="flex flex-wrap items-center gap-2"><Pill tone={tone}>{text}</Pill><b className="tabular-nums text-slate-900">{cash(i.total_amount)}</b></span>
                  </span>
                </summary>
                {!i.line_items_observed && <p className="mt-2 text-slate-600">{tl('Product lines are not available.', 'No hay detalle de productos.')}</p>}
                {i.lines.map((l, j) => (
                  <div key={j} className="mt-2 flex justify-between gap-3 pl-4 text-slate-700">
                    <span>{l.quantity ?? '—'} × {l.name}{l.price != null && tl(` at ${cash(Number(l.price))}`, ` a ${cash(Number(l.price))}`)}</span>
                    <span className="tabular-nums">{l.amount == null ? '—' : cash(Number(l.amount))}</span>
                  </div>
                ))}
              </details>
            );
          })}
        </div>
        {all.length > listed.length && <Button className="mt-3" onClick={() => showEvery(true)}>{tl(`Show all ${all.length} invoices`, `Ver las ${all.length} facturas`)}</Button>}
      </Section>

      <Section title={tl('Recent visits', 'Visitas recientes')}>
        {visits.length === 0 && <p className="text-slate-600">{tl('No visits saved yet.', 'Todavía no hay visitas guardadas.')}</p>}
        <ol className="space-y-4">
          {visits.map((v) => (
            <li key={v.created_at} className="border-l-2 border-blue-200 pl-4">
              <span className="block text-xs text-slate-600">{new Date(v.created_at).toLocaleString(localeFor(currentLang()), { dateStyle: 'medium', timeStyle: 'short' })}</span>
              {v.data.notes && <p className="whitespace-pre-line text-slate-900">{v.data.notes}</p>}
              {v.data.follow_up && <p className="whitespace-pre-line text-slate-900"><b>{tl('Follow up:', 'Seguimiento:')}</b> {v.data.follow_up}</p>}
              {v.data.counts.map((c) => (
                <p key={c.sku} className="text-slate-700">{productName(c.sku)}: {c.shelf_units != null || c.backroom_units != null || c.display_units != null ? tl(`shelf ${c.shelf_units ?? tl('not counted', 'sin contar')}, backroom ${c.backroom_units ?? tl('not counted', 'sin contar')}, display ${c.display_units ?? tl('not counted', 'sin contar')} units`, `estante ${c.shelf_units ?? 'sin contar'}, almacén ${c.backroom_units ?? 'sin contar'}, exhibición ${c.display_units ?? 'sin contar'} unidades`) : tl(`${c.stock ?? '—'} on hand, ${c.order ?? '—'} wanted (legacy)`, `${c.stock ?? '—'} en existencia, ${c.order ?? '—'} pedidas (anterior)`)}</p>
              ))}
            </li>
          ))}
        </ol>
      </Section>
    </>
  );
}
