import { useEffect, useState } from 'react';
import { api } from '../../lib/api';
import { ConnectQuickBooks } from '../../components/ui/ConnectQuickBooks';
import { isQuickBooksNotConnected } from '../../lib/quickbooks';
import { RequestOrder } from './OrderEntry';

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
  created_at: string;
  data: { notes: string; counts: { sku: string; stock: number | null; order: number | null }[] };
};
const button =
  'rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-blue-800 disabled:opacity-50';
const card = 'rounded-xl border border-slate-200 bg-white p-4 space-y-3';
const cash = (v: number | null) =>
  v == null ? 'Unknown' : v.toLocaleString('en-US', { style: 'currency', currency: 'USD' });
const past = (i: Invoice, day: string) => !!i.due_date && i.due_date < day && (i.balance_due ?? 0) > 0;
const aging = (list: Invoice[], day: string) =>
  list.filter((i) => past(i, day)).reduce((a, i) => a + Math.round(i.balance_due! * 100), 0) / 100;
function License({ a }: { a: Account }) {
  return (
    <div className={a.days != null && a.days <= 30 ? 'font-semibold text-amber-800' : 'text-slate-600'}>
      {a.permit
        ? [
            a.permit,
            a.license_type,
            a.expiry || 'Verify status',
            a.days == null ? '' : a.days < 0 ? 'Date passed · verify renewal' : a.days + ' days left',
          ]
            .filter(Boolean)
            .join(' · ')
        : 'License unlinked'}
    </div>
  );
}

export function FieldDesk() {
  const [d, set] = useState<Desk>();
  const [error, fail] = useState('');
  const [connect, needConnect] = useState(false);
  const [id, open] = useState('');
  const [q, search] = useState('');
  const [mode, view] = useState('Accounts');
  const [path, drill] = useState<string[]>([]);
  const [bucket, choose] = useState('Open');
  const [rep, filter] = useState('');
  const [area, locate] = useState<Area>();
  const load = () =>
    api
      .get<Desk>('/api/field/desk')
      .then(set)
      .catch((e) => (isQuickBooksNotConnected(e) ? needConnect(true) : fail(errText(e))));
  useEffect(() => {
    void load();
  }, []);
  const save = async (data: unknown) => {
    fail('');
    try {
      await api.post('/api/field/settings', data);
    } catch (e) {
      return fail(errText(e));
    }
    await load();
  };
  if (connect) return <ConnectQuickBooks />;
  if (!d) return <p role={error ? 'alert' : 'status'}>{error || 'Loading assigned accounts…'}</p>;
  const selected = d.accounts.find((a) => a.id === id);
  const keys = ['supplier', 'product', 'package'] as const;
  const matches = (l: Line) =>
    path.every((v, i) => (l[keys[i]] || (i === 2 ? l.sku + ' ' + l.name : 'Unmapped')) === v);
  const ar = [...d.invoices, ...d.older].filter((i) => (i.balance_due ?? 0) > 0);
  function included(i: Invoice, b: string) {
    if (b === 'Open') return true;
    if (!i.due_date) return false;
    const delta = (Date.parse(i.due_date) - Date.parse(d!.today)) / 86400000;
    return b === 'Past due' ? delta < 0 : b === 'Over 60 days' ? delta < -60 : delta >= 0 && delta < 7;
  }
  const invoices =
    mode === 'My AR'
      ? ar.filter((i) => included(i, bucket))
      : d.invoices.filter((i) => mode !== 'Products' || i.lines.some(matches));
  const rows = d.accounts.filter(
    (a) =>
      (!rep || a.rep === rep) &&
      a.name.toLowerCase().includes(q.toLowerCase()) &&
      (mode !== 'Products' || invoices.some((i) => i.customer === a.id)) &&
      (mode !== 'My AR' ||
        (bucket === 'Open' && (a.balance ?? 0) > 0) ||
        invoices.some((i) => i.customer === a.id)) &&
      (mode !== 'Renewals' || (a.days != null && a.days <= 30)),
  );
  const next = keys[path.length];
  function nearby() {
    fail('');
    locate(undefined);
    if (!navigator.geolocation) return fail('Location unavailable.');
    navigator.geolocation.getCurrentPosition(
      (p) => {
        const lat = p.coords.latitude.toFixed(3),
          lon = p.coords.longitude.toFixed(3);
        api
          .get<Area>('/api/field/nearby?lat=' + lat + '&lon=' + lon)
          .then(locate)
          .catch((e) => fail(errText(e)));
      },
      () => fail('Location permission is required for Nearby.'),
    );
  }
  return (
    <div className="space-y-3 text-sm text-slate-800">
      {error && <p role="alert">{error}</p>}
      {selected ? (
        <Profile
          key={id}
          a={selected}
          d={d}
          invoices={invoices.filter((i) => i.customer === id)}
          back={() => open('')}
          save={save}
          filtered={mode === 'Products' || mode === 'My AR'}
        />
      ) : (
        <>
          <div className="flex flex-wrap gap-2">
            {['Accounts', 'My AR', 'Renewals', 'Products', 'Nearby', ...(d.owner ? ['Team'] : [])].map(
              (m) => (
                <button
                  key={m}
                  className={button}
                  aria-pressed={mode === m}
                  onClick={() => {
                    view(m);
                    drill([]);
                    search('');
                    filter('');
                  }}
                >
                  {m}
                </button>
              ),
            )}
          </div>
          <p>Invoice history · 365 days through {d.today}. Older invoices may affect current balances.</p>
          {mode === 'Team' ? (
            <Team d={d} save={save} />
          ) : mode === 'Nearby' ? (
            <section className={card}>
              <p>
                Search within one mile. Your approximate location is shared with NY Open Data for this search.
              </p>
              <button className={button} onClick={nearby}>
                Use my location
              </button>
              {area && (
                <>
                  {area.truncated && <p>Results limited to 1,000 licenses.</p>}
                  {(['route', 'stops'] as const).map((k) => (
                    <div key={k}>
                      <h3 className="font-semibold">
                        {k === 'route' ? 'Suggested stops · straight-line miles' : 'Nearby businesses'}
                      </h3>
                      {area[k].map((s) => {
                        const last = d.invoices.find((i) => i.customer === s.account);
                        return (
                          <button
                            key={s.permit}
                            className="block py-2 text-left"
                            disabled={!s.account}
                            onClick={() => open(s.account)}
                          >
                            {s.leg != null && s.leg + ' mi · '}
                            {s.name} · {s.category} · {s.address} · {s.permit} · {s.assigned || 'Unassigned'} ·{' '}
                            {s.account
                              ? last
                                ? 'Last billed ' + last.invoice_date
                                : 'No invoices in window'
                              : s.linked
                                ? 'Assigned account'
                                : 'Unmatched · verify before visiting'}
                          </button>
                        );
                      })}
                    </div>
                  ))}
                </>
              )}
            </section>
          ) : (
            <>
              {mode === 'Products' && (
                <div className={card}>
                  <button className={button} onClick={() => drill(path.slice(0, -1))}>
                    {path.join(' / ') || 'Suppliers'} · Back
                  </button>
                  {next && (
                    <div className="flex flex-wrap gap-2">
                      {Array.from(
                        new Set(
                          invoices.flatMap((i) =>
                            i.lines
                              .filter(matches)
                              .map(
                                (l) => l[next] || (next === 'package' ? l.sku + ' ' + l.name : 'Unmapped'),
                              ),
                          ),
                        ),
                      ).map((v) => (
                        <button key={v} className={button} onClick={() => drill([...path, v])}>
                          {v}
                        </button>
                      ))}
                    </div>
                  )}
                </div>
              )}
              {(mode !== 'Products' || !next) && (
                <>
                  <input
                    className={button}
                    placeholder="Find customer"
                    value={q}
                    onChange={(e) => search(e.target.value)}
                  />
                  <select
                    className={button}
                    aria-label="Filter by rep"
                    value={rep}
                    onChange={(e) => filter(e.target.value)}
                  >
                    <option value="">All visible reps</option>
                    {Object.entries(d.staff).map(([k, n]) => (
                      <option key={k} value={k}>
                        {n}
                      </option>
                    ))}
                  </select>
                  {mode === 'My AR' && (
                    <div className={card}>
                      {!d.complete && (
                        <p>Older invoices unavailable. Totals below cover the last 365 days only.</p>
                      )}
                      {['Open', 'Next 7 days', 'Past due', 'Over 60 days'].map((b) => (
                        <button
                          className={button}
                          key={b}
                          aria-pressed={b === bucket}
                          onClick={() => choose(b)}
                        >
                          {b}{' '}
                          {cash(
                            ar
                              .filter(
                                (i) =>
                                  included(i, b) &&
                                  d.accounts.some(
                                    (a) =>
                                      a.id === i.customer &&
                                      (!rep || a.rep === rep) &&
                                      a.name.toLowerCase().includes(q.toLowerCase()),
                                  ),
                              )
                              .reduce((s, i) => s + Math.round(i.balance_due! * 100), 0) / 100,
                          )}
                        </button>
                      ))}
                      <p>Showing {bucket} invoices. Aging uses due dates. Credits are separate.</p>
                    </div>
                  )}
                  {mode === 'My AR' && bucket === 'Open' && (
                    <p>
                      Known positive balances{' '}
                      {cash(
                        rows.reduce((s, a) => s + Math.max(0, Math.round((a.balance ?? 0) * 100)), 0) / 100,
                      )}{' '}
                      · excludes credits and unknown balances
                    </p>
                  )}
                  {rows.length === 0 && <p>No matching accounts.</p>}
                  {rows.map((a) => (
                    <button
                      key={a.id}
                      className={card + ' block w-full text-left'}
                      onClick={() => open(a.id)}
                    >
                      <strong>{a.name}</strong> · {d.staff[a.rep] || 'Unassigned'} · Balance {cash(a.balance)}
                      <License a={a} />
                    </button>
                  ))}
                </>
              )}
            </>
          )}
        </>
      )}
    </div>
  );
}

type Save = (data: unknown) => Promise<void>;
function Team({ d, save }: { d: Desk; save: Save }) {
  const [ids, change] = useState(['', '', '']);
  return (
    <div className={card}>
      <p>
        Use active sales rep logins for all three levels. This grants team visibility in Field sales only.
      </p>
      {['Rep', 'Supervisor', 'District manager'].map((label, i) => (
        <select
          key={label}
          className={button}
          aria-label={label}
          value={ids[i]}
          onChange={(e) => change(ids.map((v, j) => (i === j ? e.target.value : v)))}
        >
          <option value="">{label}</option>
          {Object.entries(d.staff).map(([id, n]) => (
            <option key={id} value={id}>
              {n}
            </option>
          ))}
        </select>
      ))}
      <button
        className={button}
        disabled={ids.includes('')}
        onClick={() =>
          save({ kind: 'team', ref: 'structure', paths: { ...d.paths, [ids[0]]: ids.slice(1) } })
        }
      >
        Save reporting line
      </button>
      {Object.entries(d.paths).map(([id, p]) => (
        <div key={id}>
          {[id, ...p].map((k) => d.staff[k] || 'Inactive').join(' → ')}
          <button
            className={button}
            onClick={() => {
              const paths = { ...d.paths };
              delete paths[id];
              void save({ kind: 'team', ref: 'structure', paths });
            }}
          >
            Remove
          </button>
        </div>
      ))}
    </div>
  );
}

function Profile({
  a,
  d,
  invoices,
  back,
  save,
  filtered,
}: {
  a: Account;
  d: Desk;
  invoices: Invoice[];
  back: () => void;
  save: Save;
  filtered: boolean;
}) {
  const all = [...d.invoices, ...d.older].filter((i) => i.customer === a.id);
  const [notes, note] = useState('');
  const [values, edit] = useState<Record<string, string>>({});
  const [draft, review] = useState('');
  const [message, notify] = useState('');
  const [busy, working] = useState(false);
  // Kept until the visit is saved, so trying again cannot record it twice.
  const [visitId, nextVisit] = useState(() => crypto.randomUUID());
  const [visits, show] = useState<Visit[]>([]);
  const [permit, link] = useState(a.permit || '');
  const url = `/api/field/visit/${encodeURIComponent(a.id)}`;
  const refresh = () =>
    api
      .get<Visit[]>(url)
      .then(show)
      .catch(() => notify('Visit history unavailable.'));
  useEffect(() => {
    void refresh();
  }, [url]);
  const counts = a.products.map((p) => ({
    sku: p.sku,
    stock: values['stock' + p.sku] ? Number(values['stock' + p.sku]) : null,
    order: values['order' + p.sku] ? Number(values['order' + p.sku]) : null,
  }));
  const valid = counts.every((c) =>
    [c.stock, c.order].every((v) => v === null || (Number.isInteger(v) && v >= 0 && v <= 1000000)),
  );
  async function record() {
    working(true);
    try {
      await api.post(url, {
        id: visitId,
        counts: counts.filter((c) => c.stock !== null || c.order !== null),
        notes,
      });
      nextVisit(crypto.randomUUID());
      note('');
      // Order quantities stay: the rep may still want to send the order.
      edit((v) => Object.fromEntries(Object.entries(v).filter(([k]) => k.startsWith('order'))));
      notify('Visit saved. No order was sent.');
      await refresh();
    } catch (e) {
      notify(`${errText(e)} Your notes are still here. You can press Save visit again.`);
    } finally {
      working(false);
    }
  }
  return (
    <>
      <button className={button} onClick={back}>
        ← Back to results
      </button>
      <section className={card}>
        <h2 className="text-lg font-bold">{a.name}</h2>
        <p>
          {a.phone} {a.email} · {d.staff[a.rep]}
        </p>
        <p>
          Balance {cash(a.balance)} · Known past due {d.complete ? '' : '(365 days)'}{' '}
          {cash(aging(all, d.today))}
        </p>
        {all.some((i) => i.balance_due == null || (!i.due_date && i.balance_due > 0)) && (
          <p>Some balances or due dates are missing.</p>
        )}
        <License a={a} />
        {d.owner && (
          <>
            <input
              className={button}
              placeholder="NY license ID"
              value={permit}
              onChange={(e) => link(e.target.value)}
            />
            <button className={button} onClick={() => save({ kind: 'license', ref: a.id, permit })}>
              Link license
            </button>
          </>
        )}
      </section>
      <section className={card}>
        <h3 className="font-semibold">{filtered ? 'Matching invoices' : 'Invoices · last 365 days'}</h3>
        {invoices.map((i) => (
          <details key={i.id}>
            <summary className="cursor-pointer">
              #{i.number || i.id} · {i.invoice_date} · Total {cash(i.total_amount)} · Open{' '}
              {cash(i.balance_due)} · Due {i.due_date || 'unknown'}
            </summary>
            {!i.line_items_observed && <p>Lines unavailable</p>}
            {i.lines.map((l, j) => (
              <div key={j} className="py-1">
                {l.sku} {l.name} · {l.quantity ?? '—'} × {l.price ?? '—'} · {l.amount ?? '—'}
              </div>
            ))}
          </details>
        ))}
      </section>
      <section className={card}>
        <h3 className="font-semibold">Usual products · all account purchases</h3>
        {a.partial && <p>Incomplete line history. Quantities reflect available lines only.</p>}
        {a.products.map((p) => {
          const l = all.find((i) => i.id === p.invoice)?.lines.find((x) => x.sku === p.sku);
          return (
            <div key={p.sku} className="border-t py-3">
              {l?.image && <img loading="lazy" src={l.image} alt="" width="48" height="64" />}
              <strong>
                {p.name} · {p.sku}
              </strong>{' '}
              {l?.package}
              <p>
                Last {p.last} · Qty {p.previous ?? '—'} · YTD {p.ytd ?? '—'}
              </p>
              {a.mine &&
                ['stock', 'order'].map((k) => (
                  <label key={k} className="mr-4 inline-block">
                    {k === 'stock' ? 'On hand' : 'Order'}{' '}
                    <input
                      className={button + ' w-24'}
                      type="number"
                      min="0"
                      value={values[k + p.sku] || ''}
                      onChange={(e) => {
                        review('');
                        edit({ ...values, [k + p.sku]: e.target.value });
                      }}
                    />
                  </label>
                ))}
              {d.owner && (
                <details>
                  <summary>Product details</summary>
                  <form
                    onSubmit={(e) => {
                      e.preventDefault();
                      const f = new FormData(e.currentTarget);
                      void save({
                        kind: 'product',
                        ref: p.sku,
                        supplier: f.get('supplier'),
                        product: f.get('product'),
                        package: f.get('package'),
                        image: l?.image || '',
                      });
                    }}
                  >
                    {(['supplier', 'product', 'package'] as const).map((k) => (
                      <input
                        key={k}
                        className={button}
                        name={k}
                        aria-label={k}
                        placeholder={k}
                        defaultValue={l?.[k] || ''}
                      />
                    ))}
                    <button className={button}>Save product</button>
                  </form>
                </details>
              )}
            </div>
          );
        })}
        {a.mine && (
          <>
            <textarea
              className={button + ' w-full'}
              maxLength={4000}
              placeholder="Visit notes and next steps"
              value={notes}
              onChange={(e) => note(e.target.value)}
            />
            <button
              className={button + ' mr-2'}
              disabled={busy || !valid || (!notes.trim() && !Object.values(values).some(Boolean))}
              onClick={record}
            >
              Save visit
            </button>
            <button
              className={button}
              disabled={!valid || !counts.some((c) => c.order)}
              onClick={() =>
                review(
                  [
                    a.name,
                    ...counts
                      .map((c, i) => (c.order ? c.order + ' ' + a.products[i].name : ''))
                      .filter(Boolean),
                  ].join('\n'),
                )
              }
            >
              Review order
            </button>
            {!valid && <p>Use whole quantities from 0 to 1,000,000.</p>}
            {draft && (
              <>
                <p>
                  Check the customer, products and quantities below before sending. Edit the draft to add
                  other products.
                </p>
                <RequestOrder
                  key={draft}
                  rep
                  initialText={draft}
                  onSent={() => {
                    review('');
                    edit(Object.fromEntries(Object.entries(values).filter(([k]) => k.startsWith('stock'))));
                    notify('Sent to order entry.');
                  }}
                />
              </>
            )}
          </>
        )}
        <p role="status">{message}</p>
        <h3>Recent visits</h3>
        {visits.map((v) => (
          <div key={v.created_at}>
            {new Date(v.created_at).toLocaleString()} · {v.data.notes}
            {v.data.counts.map((c) => (
              <p key={c.sku}>
                {c.sku} · Stock {c.stock ?? '—'} · Requested {c.order ?? '—'}
              </p>
            ))}
          </div>
        ))}
      </section>
    </>
  );
}
