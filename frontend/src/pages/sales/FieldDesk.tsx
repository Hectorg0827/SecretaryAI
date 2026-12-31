import { useEffect, useState } from 'react';
import { ArrowLeft, ChevronRight, Mail, MapPin, Phone, Search } from 'lucide-react';
import { api } from '../../lib/api';
import { ConnectQuickBooks } from '../../components/ui/ConnectQuickBooks';
import { isQuickBooksNotConnected } from '../../lib/quickbooks';
import { VisitWorkspace } from './VisitWorkspace';
import { Prospecting, PlacementOpportunities } from './Prospecting';
import { Goals } from './Goals';
import { Bars, byMonth, MonthChart } from './fieldCharts';
import { Button, buttonClass, card, field, Pill, Section, Tile, type Tone } from './fieldUi';

const errText = (e: unknown) => (e instanceof Error ? e.message : 'Something went wrong; nothing was changed.');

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
const cash = (v: number | null) =>
  v == null ? 'Unknown' : v.toLocaleString('en-US', { style: 'currency', currency: 'USD' });
const day = (iso: string) =>
  new Date(iso + 'T12:00:00Z').toLocaleDateString('en-US', { timeZone: 'UTC', month: 'short', day: 'numeric', year: 'numeric' });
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
const TABS = ['Overview', 'Customers', 'Money owed', 'Licenses', 'Products', 'Nearby', 'Prospecting'] as const;
type Mode = (typeof TABS)[number] | 'Goals' | 'Team';

function licenseState(a: Account): { tone: Tone; text: string } {
  if (!a.permit) return { tone: 'neutral', text: 'License not linked' };
  if (a.days == null) return { tone: 'warn', text: 'License: check status' };
  if (a.days < 0) return { tone: 'bad', text: 'License date passed: check renewal' };
  if (a.days <= 30) return { tone: 'warn', text: a.days === 0 ? 'License expires today' : `License expires in ${a.days} days` };
  return { tone: 'good', text: `License to ${day(a.expiry)}` };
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
          {late > 0 && <Pill tone="bad">{cash(late)} past due</Pill>}
          <Pill tone={license.tone}>{license.text}</Pill>
        </span>
      </span>
      <span className="shrink-0 text-right">
        <span className="block text-xs text-slate-600">{owed === undefined ? 'Balance' : 'Unpaid'}</span>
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
  const [d, set] = useState<Desk>();
  const [error, fail] = useState('');
  const [connect, needConnect] = useState(false);
  const first = startAt(asked);
  const [id, open] = useState(customer ?? '');
  const [q, search] = useState('');
  const [mode, view] = useState<Mode>(first.mode);
  const [path, drill] = useState<string[]>([]);
  const [bucket, choose] = useState(first.bucket);
  const [rep, filter] = useState('');
  const [area, locate] = useState<Area>();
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
      <div className="space-y-3">{alert}<Button onClick={() => { fail(''); void load(); }}>Try again</Button></div>
    ) : (
      <div role="status" className="space-y-4">
        <span className="text-sm text-slate-600">Reading your customers and invoices…</span>
        <div aria-hidden="true" className="grid animate-pulse gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {[0, 1, 2, 3].map((n) => <div key={n} className="h-28 rounded-xl bg-slate-200" />)}
        </div>
      </div>
    );
  }

  const selected = d.accounts.find((a) => a.id === id);
  // One filter row: everything below it uses the same customers.
  const accounts = d.accounts.filter((a) => (!rep || a.rep === rep) && a.name.toLowerCase().includes(q.trim().toLowerCase()));
  const shown = new Map(accounts.map((a) => [a.id, a]));
  const billed = d.invoices.filter((i) => shown.has(i.customer));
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
  const months = byMonth(billed, d.today);
  const repName = (a: Account) => d.staff[a.rep] || 'No rep assigned';
  const go = (m: Mode, b = 'All') => { view(m); drill([]); choose(b); };

  const keys = ['supplier', 'product', 'package'] as const;
  const nameOf = (l: Line, k: number) => l[keys[k]] || (k === 2 ? l.name : 'Not sorted yet');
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
    if (!navigator.geolocation) return fail('Location unavailable.');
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
      () => { find(false); fail('Location permission is required for Nearby.'); },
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
    ? <p className={`${card} text-center text-slate-600`}>No matching customers.</p>
    : <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
      {rows.map((a) => <Customer key={a.id} a={a} rep={repName(a)} owed={owed?.get(a.id)} late={lateBy.get(a.id) ?? 0} onOpen={() => open(a.id)} />)}
    </div>);
  const partial = !d.complete && <p className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-amber-900">Older unpaid invoices could not be read. These totals cover the last 365 days only.</p>;

  return (
    <div className="space-y-4 text-sm text-slate-800">
      {alert}
      <div role="group" aria-label="Field sales views" className="flex flex-wrap gap-1 rounded-xl bg-slate-200/70 p-1 sm:inline-flex">
        {[...TABS, ...(d.sets_goals ? (['Goals'] as const) : []), ...(d.owner ? (['Team'] as const) : [])].map((m) => (
          <button key={m} type="button" aria-pressed={mode === m} onClick={() => go(m)}
            className={`min-h-9 rounded-lg px-3 text-sm font-medium transition-colors focus-visible:outline-2 focus-visible:outline-blue-600 ${mode === m ? 'bg-white text-blue-700 shadow-sm' : 'text-slate-700 hover:bg-white/60'}`}>
            {m}
          </button>
        ))}
      </div>

      {mode !== 'Team' && mode !== 'Goals' && mode !== 'Nearby' && mode !== 'Prospecting' && (
        <div className="flex flex-wrap gap-2">
          <label className="relative min-w-0 flex-1 sm:max-w-xs">
            <Search size={16} aria-hidden="true" className="pointer-events-none absolute left-3 top-3 text-slate-500" />
            <input className={`${field} w-full pl-9!`} aria-label="Find customer" placeholder="Find customer" value={q} onChange={(e) => search(e.target.value)} />
          </label>
          {Object.keys(d.staff).length > 1 && (
            <select className={field} aria-label="Filter by rep" value={rep} onChange={(e) => filter(e.target.value)}>
              <option value="">All reps</option>
              {Object.entries(d.staff).map(([k, n]) => <option key={k} value={k}>{n}</option>)}
            </select>
          )}
        </div>
      )}

      {mode === 'Overview' && (
        <>
          {partial}
          <div className="grid grid-cols-2 gap-3 sm:gap-4 xl:grid-cols-4">
            <Tile label="Billed this month" value={cash(months[11].total)} note={`${cash(months[10].total)} in all of last month`} />
            <Tile label="Unpaid invoices" value={cash(add(unpaid.map((i) => i.balance_due)))} note={`${unpaid.length} open`} onClick={() => go('Money owed')} />
            <Tile label="Past due" value={cash(add(late.map((i) => i.balance_due)))} tone={late.length ? 'bad' : 'good'}
              note={late.length ? `${lateBy.size} ${lateBy.size === 1 ? 'customer' : 'customers'} to call` : 'Nothing past due'} onClick={() => go('Money owed', 'Past due')} />
            <Tile label="Licenses to renew" value={linked ? String(renew.length) : '—'} tone={linked ? (renew.length ? 'warn' : 'good') : undefined}
              note={linked ? (renew.length ? 'Within 30 days or passed' : 'None within 30 days') : 'No licenses linked yet'} onClick={() => go('Licenses')} />
          </div>
          <Section title="Billed by month" note="Invoices only. Credits and refunds are not taken off.">
            <MonthChart months={months} today={d.today} />
          </Section>
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
            <Section title="Biggest customers" note="Billed in the last 365 days">
              <Bars rows={perCustomer(billed, (i) => i.total_amount).slice(0, 6)} onPick={open} empty="No invoices yet." />
            </Section>
            <Section title="Call first" note="Most money past due">
              <Bars rows={perCustomer(late, (i) => i.balance_due).slice(0, 6).map((r) => ({ ...r, color: RED }))} onPick={open} empty="Nobody is past due." />
            </Section>
          </div>
        </>
      )}

      {mode === 'Customers' && list(accounts)}

      {mode === 'Money owed' && (
        <>
          {partial}
          <Section title="Unpaid invoices by due date" note="Press a row to see those customers. Credits are not included."
            actions={bucket !== 'All' && <Button kind="quiet" onClick={() => choose('All')}>Show all</Button>}>
            <Bars picked={bucket} onPick={(b) => choose(b === bucket ? 'All' : b)} empty=""
              rows={BUCKETS.map((b) => {
                const rows = unpaid.filter((i) => b.has(daysLate(i, d.today)));
                return { key: b.id, label: b.id, value: add(rows.map((i) => i.balance_due)), note: `${rows.length} ${rows.length === 1 ? 'invoice' : 'invoices'}`, color: b.color };
              }).filter((r) => r.key !== 'No due date' || r.value > 0)} />
          </Section>
          <h2 className="text-base font-semibold text-slate-900">{bucket === 'All' ? 'Everyone with unpaid invoices' : bucket}</h2>
          {(() => {
            const owed = perCustomer(inBucket, (i) => i.balance_due);
            return list(owed.map((r) => shown.get(r.key)!), new Map(owed.map((r) => [r.key, r.value])));
          })()}
        </>
      )}

      {mode === 'Licenses' && (
        <>
          <p className="text-slate-600">{linked} of {accounts.length} customers have a New York license linked. These expire within 30 days or have passed.</p>
          {renew.length ? list(renew) : <p className={`${card} text-center text-slate-600`}>{linked ? 'Nothing to renew in the next 30 days.' : `No licenses linked yet.${d.owner ? ' Open a customer to link one.' : ' The owner can link them.'}`}</p>}
        </>
      )}

      {mode === 'Products' && (
        <Section title={path.length < 3 ? ['Sales by supplier', 'Sales by product', 'Sales by size'][path.length] : 'Customers who bought this'}
          note={path.length ? path.join(' › ') : 'Billed in the last 365 days. Press a row to look inside.'}
          actions={path.length > 0 && <Button onClick={() => drill(path.slice(0, -1))}><ArrowLeft size={16} aria-hidden="true" />Back</Button>}>
          <Bars rows={productBars} onPick={(key) => (path.length < 3 ? drill([...path, key]) : open(key))} empty="No product sales found." />
          {lines.some(({ l }) => l.amount == null) && <p className="mt-3 text-amber-900">Some invoice lines have no amount, so these totals may be low.</p>}
          {billed.some((i) => !i.line_items_observed) && <p className="mt-3 text-amber-900">Some invoices came without product lines and are not counted here.</p>}
        </Section>
      )}

      {mode === 'Prospecting' && <Prospecting />}

      {mode === 'Nearby' && (
        <>
          <Section title="Licensed businesses near you" note="Within one mile. Your approximate location is shared with NY Open Data for this search.">
            <Button kind="primary" onClick={nearby} disabled={finding}><MapPin size={16} aria-hidden="true" />{finding ? 'Searching…' : 'Use my location'}</Button>
            {area?.truncated && <p className="mt-3 text-amber-900">Only the first 1,000 licenses are shown.</p>}
          </Section>
          {area && (['route', 'stops'] as const).map((k) => (
            <Section key={k} title={k === 'route' ? 'Suggested stops' : `All nearby businesses (${area.stops.length})`} note={k === 'route' ? 'In order, by straight-line distance' : undefined}>
              {area[k].length === 0 && <p className="text-slate-600">Nothing found here.</p>}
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
                          {s.linked ? <Pill tone="info">{s.assigned ? `Customer of ${s.assigned}` : 'Customer'}</Pill> : <Pill>Not matched: check first</Pill>}
                          {s.account && <Pill>{last ? `Last billed ${day(last.invoice_date)}` : 'No invoices in the last year'}</Pill>}
                        </span>
                      </span>
                      {s.account && <Button onClick={() => open(s.account)}>Open</Button>}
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
      <p className="text-xs text-slate-600">Invoices from the last 365 days, through {day(d.today)}.</p>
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
    <Section title="Who reports to whom" note="Supervisors and district managers see their reps’ customers in Field sales only. All three need a sales rep login.">
      <div className="flex flex-wrap gap-2">
        {['Rep', 'Supervisor', 'District manager'].map((label, i) => (
          <select key={label} className={field} aria-label={label} value={ids[i]} onChange={(e) => change(ids.map((v, j) => (i === j ? e.target.value : v)))}>
            <option value="">{label}</option>
            {Object.entries(d.staff).map(([id, n]) => <option key={id} value={id}>{n}</option>)}
          </select>
        ))}
        <Button kind="primary" disabled={ids.includes('')}
          onClick={() => save({ kind: 'team', ref: 'structure', paths: { ...d.paths, [ids[0]]: ids.slice(1) } })}>
          Save reporting line
        </Button>
      </div>
      <ul className="mt-4 divide-y divide-slate-100">
        {Object.entries(d.paths).map(([id, p]) => (
          <li key={id} className="flex flex-wrap items-center justify-between gap-2 py-2">
            <span>{[id, ...p].map((k) => d.staff[k] || 'Inactive').join(' → ')}</span>
            <Button kind="quiet" onClick={() => {
              const paths = { ...d.paths };
              delete paths[id];
              void save({ kind: 'team', ref: 'structure', paths });
            }}>
              Remove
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
  const refresh = () => api.get<Visit[]>(url).then(show).catch(() => notify('Visit history unavailable.'));
  useEffect(() => { void refresh(); }, [url]);
  const license = licenseState(a);
  const owed = all.filter((i) => isLate(i, d.today));
  const listed = every ? all : all.slice(0, 8);
  const productName = (sku: string) => a.products.find((p) => p.sku === sku)?.name ?? sku;
  return (
    <>
      <Button kind="quiet" onClick={back}><ArrowLeft size={16} aria-hidden="true" />All customers</Button>
      <section className={card}>
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="text-xl font-bold text-slate-900">{a.name}</h2>
            <p className="mt-0.5 text-slate-600">{d.staff[a.rep] || 'No rep assigned'}</p>
            <p className="mt-2 flex flex-wrap gap-1.5"><Pill tone={license.tone}>{license.text}</Pill>
              {a.permit && <Pill>{[a.license_type, `No. ${a.permit}`].filter(Boolean).join(' · ')}</Pill>}</p>
          </div>
          <div className="flex flex-wrap gap-2">
            {a.phone && <a className={buttonClass()} href={`tel:${a.phone.replace(/[^\d+]/g, '')}`}><Phone size={16} aria-hidden="true" />Call</a>}
            {a.email && <a className={buttonClass()} href={`mailto:${a.email}`}><Mail size={16} aria-hidden="true" />Email</a>}
          </div>
        </div>
        {d.owner && (
          <div className="mt-4 flex flex-wrap gap-2 border-t border-slate-100 pt-4">
            <select className={field} aria-label="License state" value={licenseMarket} onChange={e => setLicenseMarket(e.target.value === 'NJ' ? 'NJ' : 'NY')}><option value="NY">New York</option><option value="NJ">New Jersey</option></select>
            <input className={field} aria-label="State license ID" placeholder="License ID" value={permit} onChange={(e) => link(e.target.value)} />
            <Button onClick={() => save({ kind: 'license', ref: a.id, permit, license_state: licenseMarket })}>Link license</Button>
          </div>
        )}
      </section>

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 sm:gap-4">
        <Tile label="Balance" value={cash(a.balance)} />
        <Tile label={d.complete ? 'Past due' : 'Past due, last 365 days'} value={cash(add(owed.map((i) => i.balance_due)))} tone={owed.length ? 'bad' : 'good'}
          note={owed.length ? `${owed.length} ${owed.length === 1 ? 'invoice' : 'invoices'}` : 'Nothing past due'} />
        <Tile label="Last invoice" value={mine[0] ? day(mine[0].invoice_date) : '—'} note={mine[0] ? cash(mine[0].total_amount) : 'None in the last year'} />
      </div>
      {all.some((i) => i.balance_due == null || (!i.due_date && i.balance_due > 0)) && (
        <p className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-amber-900">Some balances or due dates are missing, so past due may be higher.</p>
      )}

      {a.mine && <PlacementOpportunities accountId={a.id} accountName={a.name} />}
      {a.mine ? <VisitWorkspace accountId={a.id} accountName={a.name} history={a.products} onSaved={refresh}
        followUp={openFollowUp(visits)} lastOrder={mine.find((i) => i.lines.length > 0)?.lines ?? []}/> : <>
      <Section title="Usual products" note="What this customer buys">
        {a.partial && <p className="mb-3 text-amber-900">Some invoices came without product lines, so quantities may be low.</p>}
        {a.products.length === 0 && <p className="text-slate-600">No products bought in the last year.</p>}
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
                      <span className="block text-xs text-slate-600">Last bought {p.previous ?? 'an unknown amount'} on {day(p.last)} · {p.ytd ?? 'Unknown'} this year</span>
                    </div>
                  </div>

                </div>
                {d.owner && (
                  <details className="mt-2">
                    <summary className="cursor-pointer text-xs font-medium text-blue-700">Sort this product</summary>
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
                        <input key={k} className={field} name={k} aria-label={label} placeholder={label} defaultValue={l?.[k] || ''} />
                      ))}
                      <label className="text-xs">Units per case<input className={field+' block'} type="number" min={1} max={1000} name="units_per_case" defaultValue={l?.units_per_case??''}/></label>
                      <label className="text-xs">Product image path<input className={field+' block'} name="image" placeholder="/products/product.png" defaultValue={l?.image??''}/></label>
                      <button type="submit" className={buttonClass()}>Save product</button>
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
      <Section title="Billed by month" note="Invoices only. Credits and refunds are not taken off.">
        <MonthChart months={byMonth(mine, d.today)} today={d.today} />
      </Section>

      <Section title="Invoices" note="Last 365 days, and any older ones still unpaid">
        {all.length === 0 && <p className="text-slate-600">No invoices.</p>}
        <div className="divide-y divide-slate-100">
          {listed.map((i) => {
            const n = daysLate(i, d.today);
            const [tone, text]: [Tone, string] = i.balance_due == null ? ['neutral', 'Balance unknown']
              : i.balance_due <= 0 ? ['good', 'Paid']
                : n == null ? ['neutral', `${cash(i.balance_due)} open, no due date`]
                  : n > 0 ? ['bad', `${cash(i.balance_due)} · ${n} ${n === 1 ? 'day' : 'days'} late`]
                    : ['info', `${cash(i.balance_due)} due ${day(i.due_date!)}`];
            return (
              <details key={i.id} className="py-3">
                <summary className="cursor-pointer">
                  <span className="inline-flex w-[calc(100%-1.5rem)] flex-wrap items-center justify-between gap-2 align-middle">
                    <span><b className="font-semibold text-slate-900">#{i.number || i.id}</b> <span className="text-slate-600">{day(i.invoice_date)}</span></span>
                    <span className="flex flex-wrap items-center gap-2"><Pill tone={tone}>{text}</Pill><b className="tabular-nums text-slate-900">{cash(i.total_amount)}</b></span>
                  </span>
                </summary>
                {!i.line_items_observed && <p className="mt-2 text-slate-600">Product lines are not available.</p>}
                {i.lines.map((l, j) => (
                  <div key={j} className="mt-2 flex justify-between gap-3 pl-4 text-slate-700">
                    <span>{l.quantity ?? '—'} × {l.name}{l.price != null && ` at ${cash(Number(l.price))}`}</span>
                    <span className="tabular-nums">{l.amount == null ? '—' : cash(Number(l.amount))}</span>
                  </div>
                ))}
              </details>
            );
          })}
        </div>
        {all.length > listed.length && <Button className="mt-3" onClick={() => showEvery(true)}>Show all {all.length} invoices</Button>}
      </Section>

      <Section title="Recent visits">
        {visits.length === 0 && <p className="text-slate-600">No visits saved yet.</p>}
        <ol className="space-y-4">
          {visits.map((v) => (
            <li key={v.created_at} className="border-l-2 border-blue-200 pl-4">
              <span className="block text-xs text-slate-600">{new Date(v.created_at).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}</span>
              {v.data.notes && <p className="whitespace-pre-line text-slate-900">{v.data.notes}</p>}
              {v.data.follow_up && <p className="whitespace-pre-line text-slate-900"><b>Follow up:</b> {v.data.follow_up}</p>}
              {v.data.counts.map((c) => (
                <p key={c.sku} className="text-slate-700">{productName(c.sku)}: {c.shelf_units != null || c.backroom_units != null || c.display_units != null ? `shelf ${c.shelf_units ?? 'not counted'}, backroom ${c.backroom_units ?? 'not counted'}, display ${c.display_units ?? 'not counted'} units` : `${c.stock ?? '—'} on hand, ${c.order ?? '—'} wanted (legacy)`}</p>
              ))}
            </li>
          ))}
        </ol>
      </Section>
    </>
  );
}
