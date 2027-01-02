import { useCallback, useEffect, useRef, useState, type FormEvent, type ReactNode } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useAuth } from '../hooks/useAuth';
import { api } from '../lib/api';
import { tl, useT } from '../lib/i18n';
import {
  salesOps, checkBadge, ORDER_CHANNELS,
  type AccountExplain, type ChannelRow, type ChannelSummary, type Contest, type OrderChannel, type DeliveryPlan, type DormantAccount, type LeaderRow,
  type Payout, type QueueOrder, type ReturnsAnalytics, type SalesResponse, type ScorecardResponse,
} from '../lib/salesOps';

type TabId = 'field' | 'entry' | 'scorecards' | 'contests' | 'orders' | 'delivery' | 'service' | 'accounts';

// desk = needs view_orders (order desk); sales = needs view_own_accounts.
const ALL_TABS: { id: TabId; label: string; es: string; desk?: boolean; sales?: boolean; entry?: boolean }[] = [
  { id: 'scorecards', label: 'Scorecards & Reports', es: 'Resultados e informes', sales: true },
  { id: 'field', label: 'Field sales', es: 'Ventas de campo', sales: true },
  { id: 'contests', label: 'Contests', es: 'Concursos', sales: true },
  { id: 'entry', label: 'Order Entry', es: 'Entrada de pedidos', entry: true },
  { id: 'orders', label: 'Order Queue', es: 'Cola de pedidos' },
  { id: 'delivery', label: 'Delivery Planning', es: 'Plan de entregas', desk: true },
  { id: 'service', label: 'Customer Service', es: 'Servicio al cliente' },
  { id: 'accounts', label: 'Account Intelligence', es: 'Análisis de clientes', sales: true },
];

// The person's own calendar day. toISOString() is UTC: already tomorrow in the evening.
const today = () => localIsoDate(new Date());
const daysAgo = (n: number) => {
  const d = new Date();
  d.setDate(d.getDate() - n);
  return localIsoDate(d);
};
import { CustomerPicker, Picker, ProductPicker, stateCode, StatePicker } from '../components/ui/Picker';
import type { CustomerChoice } from '../lib/pick';
import { PeriodPicker } from '../components/ui/PeriodPicker';
import { usePeriod } from '../lib/period';
import { useDig, type Kind, type Step } from '../lib/dig';
import { FieldDesk } from './sales/FieldDesk';
import { OrderEntry } from './sales/OrderEntry';
import { ConnectQuickBooks } from '../components/ui/ConnectQuickBooks';
import { isQuickBooksNotConnected } from '../lib/quickbooks';
import { localIsoDate } from '../lib/localDate';
import { clearViewCache, readViewCache, writeViewCache } from '../lib/viewCache';

const errText = (e: unknown) => (e instanceof Error ? e.message : 'Something went wrong; nothing was changed.');

function Panel({ title, children, actions }: { title: string; children: ReactNode; actions?: ReactNode }) {
  return (
    <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
      <div className="mb-3 flex items-center gap-2">
        <h2 className="text-base font-semibold text-slate-900">{title}</h2>
        <div className="ml-auto flex gap-2">{actions}</div>
      </div>
      {children}
    </section>
  );
}

function Notice({ error }: { error: string | null }) {
  if (!error) return null;
  return <div role="alert" className="mb-3 rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-700">{error}</div>;
}

const btn = 'inline-flex min-h-9 items-center justify-center rounded-lg px-4 py-2 text-sm font-semibold shadow-sm transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 disabled:opacity-50 bg-blue-600 text-white hover:bg-blue-700';
const btnLight = 'inline-flex min-h-9 items-center justify-center rounded-lg px-4 py-2 text-sm font-semibold shadow-sm transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 disabled:opacity-50 border border-slate-300 bg-white text-slate-700 hover:bg-slate-50';
const input = 'rounded-lg border border-slate-300 px-2 py-1 text-sm';
/** A name or figure that opens what is behind it. */
const digs = 'min-h-8 text-left font-medium text-blue-700 hover:underline focus-visible:outline-2 focus-visible:outline-blue-600';

// ── Scorecards & reports ─────────────────────────────────────────────────────

function ScorecardsTab({ margins }: { margins: boolean }) {
  // From Home: the same dates as the figure that was clicked.
  const [period, setPeriod] = usePeriod('30d');
  const { start, end } = period;
  const { open } = useDig();
  const dig = (...steps: Step[]) => open({ start, end, steps });
  const [groupBy, setGroupBy] = useState('brand');
  const cacheKey = `sales-desk:scorecards:${start}:${end}:${groupBy}`;
  const cached = readViewCache<{ cards: ScorecardResponse; report: SalesResponse }>(cacheKey);
  const [cards, setCards] = useState<ScorecardResponse | null>(() => cached?.cards ?? null);
  const [report, setReport] = useState<SalesResponse | null>(() => cached?.report ?? null);
  const [error, setError] = useState<string | null>(null);
  const [needsQuickBooks, setNeedsQuickBooks] = useState(false);
  const latest = useRef('');
  const load = useCallback(() => {
    const key = `sales-desk:scorecards:${start}:${end}:${groupBy}`;
    const warm = readViewCache<{ cards: ScorecardResponse; report: SalesResponse }>(key);
    if (warm) {
      setCards(warm.cards);
      setReport(warm.report);
    }
    latest.current = key; // a slow answer about earlier dates is not shown under these
    if (!warm) { setCards(null); setReport(null); }
    setError(null); setNeedsQuickBooks(false);
    Promise.all([salesOps.scorecards(start, end), salesOps.sales(start, end, groupBy)])
      .then(([c, r]) => {
        writeViewCache(key, { cards: c, report: r });
        if (latest.current === key) { setCards(c); setReport(r); }
      })
      .catch((e) => {
        clearViewCache(key);
        if (latest.current !== key) return;
        setCards(null); setReport(null); setNeedsQuickBooks(isQuickBooksNotConnected(e)); setError(errText(e));
      });
  }, [start, end, groupBy]);
  useEffect(() => { load(); }, [load]);
  return (
    <div className="space-y-4">
      <PeriodPicker value={period} onChange={setPeriod} />
      {needsQuickBooks ? <ConnectQuickBooks /> : <Notice error={error} />}
      {!cards && !error && !needsQuickBooks && <p role="status" className="text-sm text-slate-600">{tl('Reading your QuickBooks…', 'Leyendo su QuickBooks…')}</p>}
      <Panel title="Rep scorecards">
        {cards && cards.scorecards.length === 0 && <p className="text-sm text-slate-500">No sales in this period.</p>}
        {cards && cards.scorecards.length > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead><tr className="text-left text-xs text-slate-500">
                <th>Rep</th><th>Revenue</th><th>Accounts</th><th>Per account</th><th>New</th><th>Reactivated</th>{margins && <th>Margin</th>}
              </tr></thead>
              <tbody>
                {cards.scorecards.map((c) => (
                  <tr key={c.rep_key || 'none'} className="border-t border-slate-100">
                    <td><button type="button" className={digs} onClick={() => dig({ kind: 'rep', key: c.rep_key })}>{c.rep_label}</button></td>
                    <td><button type="button" className={digs} aria-label={tl(`Sales of ${c.rep_label}: $${c.revenue}`, `Ventas de ${c.rep_label}: $${c.revenue}`)} onClick={() => open({ start, end, steps: [{ kind: 'rep', key: c.rep_key }], by: 'document' })}>${c.revenue}</button></td>
                    <td><button type="button" className={digs} aria-label={tl(`Customers of ${c.rep_label}: ${c.accounts_ordering}`, `Clientes de ${c.rep_label}: ${c.accounts_ordering}`)} onClick={() => dig({ kind: 'rep', key: c.rep_key })}>{c.accounts_ordering}</button></td>
                    <td>{c.revenue_per_account ? `$${c.revenue_per_account}` : '—'}</td>
                    <td>{c.new_accounts}</td><td>{c.reactivations}</td>
                    {margins && <td title={`Cost known for ${c.margin_cost_coverage_pct ?? 0}% of revenue`}>
                      {c.gross_margin ? `$${c.gross_margin} (${c.gross_margin_pct}%)` : 'unknown'}
                      {c.gross_margin && !c.margin_complete && <span className="ml-1 text-xs text-amber-700">partial</span>}
                    </td>}
                  </tr>
                ))}
              </tbody>
            </table>
            {margins && <p className="mt-2 text-xs text-slate-500">{cards.basis?.margin}</p>}
          </div>
        )}
      </Panel>
      <Panel title="Sales report" actions={(
        <select aria-label="Group by" className={input} value={groupBy} onChange={(e) => setGroupBy(e.target.value)}>
          {['brand', 'rep', 'territory', 'state', 'account', 'item'].map((g) => <option key={g} value={g}>By {g}</option>)}
        </select>
      )}>
        {report && (
          <div className="overflow-x-auto"><table className="w-full text-sm">
            <thead><tr className="text-left text-xs text-slate-500"><th>{groupBy}</th><th>Revenue</th><th>Share</th><th>Accounts</th>{margins && <th>Margin</th>}</tr></thead>
            <tbody>
              {report.rows.map((r) => (
                <tr key={r.key || 'unknown'} className="border-t border-slate-100">
                  <td><button type="button" className={digs} onClick={() => dig({ kind: groupBy as Kind, key: r.key })}>{r.label}</button></td>
                  <td><button type="button" className={digs} aria-label={tl(`Sales of ${r.label}: $${r.revenue}`, `Ventas de ${r.label}: $${r.revenue}`)} onClick={() => open({ start, end, steps: [{ kind: groupBy as Kind, key: r.key }], by: 'document' })}>${r.revenue}</button></td><td>{r.share_pct ?? '—'}%</td><td>{r.accounts}</td>
                  {margins && <td>{r.gross_margin ? `$${r.gross_margin}` : 'unknown'}</td>}
                </tr>
              ))}
              <tr className="border-t font-semibold"><td>Total</td><td><button type="button" className={digs} aria-label={tl(`All sales: $${report.total_revenue}`, `Todas las ventas: $${report.total_revenue}`)} onClick={() => dig()}>${report.total_revenue}</button></td><td /><td />{margins && <td />}</tr>
            </tbody>
          </table></div>
        )}
      </Panel>
    </div>
  );
}

// ── Contests ─────────────────────────────────────────────────────────────────

type Member = { id: string; name: string };
const readReps = () => api.get<{ reps: Member[] }>('/api/accounts/reps/list').then((r) => r.reps);

function ContestsTab({ canManage }: { canManage: boolean }) {
  const [contests, setContests] = useState<Contest[]>([]);
  const [selected, setSelected] = useState<Contest | null>(null);
  const [board, setBoard] = useState<LeaderRow[] | null>(null);
  const [payouts, setPayouts] = useState<Payout[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [form, setForm] = useState({ name: '', metric: 'revenue', start: daysAgo(30), end: today(), participants: [] as Member[], prizes: '500.00, 250.00' });
  const load = useCallback(() => {
    salesOps.contests().then((r) => setContests(r.contests)).catch((e) => setError(errText(e)));
  }, []);
  useEffect(() => { load(); }, [load]);
  const open = (c: Contest) => {
    setSelected(c); setBoard(null); setError(null);
    salesOps.leaderboard(c.id).then((r) => setBoard(r.rows)).catch((e) => setError(errText(e)));
    if (canManage) salesOps.payouts(c.id).then((r) => setPayouts(r.payouts)).catch(() => setPayouts([]));
  };
  const create = (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    salesOps.createContest({
      name: form.name, metric: form.metric, period_start: form.start, period_end: form.end,
      participant_user_ids: form.participants.map((p) => p.id),
      payout_rule: { type: 'rank_prizes', prizes: form.prizes.split(',').map((s) => s.trim()).filter(Boolean) },
    }).then(load).catch((err) => setError(errText(err)));
  };
  const decide = (p: Payout, d: 'approve' | 'reject') => selected && salesOps.decidePayout(selected.id, p.id, d)
    .then(() => open(selected)).catch((e) => setError(errText(e)));
  return (
    <div className="space-y-4">
      <Notice error={error} />
      {canManage && (
        <Panel title="New contest">
          <form onSubmit={create} className="flex flex-wrap items-start gap-2 text-sm">
            <input aria-label="Contest name" placeholder="Name" className={input} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
            <select aria-label="Metric" className={input} value={form.metric} onChange={(e) => setForm({ ...form, metric: e.target.value })}>
              {['revenue', 'cases', 'gross_margin', 'accounts_sold', 'new_accounts', 'reactivations'].map((m) => <option key={m}>{m}</option>)}
            </select>
            <input aria-label="Start" type="date" className={input} value={form.start} onChange={(e) => setForm({ ...form, start: e.target.value })} />
            <input aria-label="End" type="date" className={input} value={form.end} onChange={(e) => setForm({ ...form, end: e.target.value })} />
            <div>
              <Picker label="Add a rep" choices={readReps} value="" clearOnPick required={form.participants.length === 0}
                onPick={(p) => { if (p && !form.participants.some((x) => x.id === p.id)) setForm({ ...form, participants: [...form.participants, p] }); }} />
              {form.participants.length > 0 && <ul aria-label="Reps in this contest" className="mt-1 flex max-w-64 flex-wrap gap-1">{form.participants.map((p) => (
                <li key={p.id}><button type="button" aria-label={`Remove ${p.name}`} className="min-h-7 rounded-full bg-blue-50 px-2.5 text-xs font-semibold text-blue-800"
                  onClick={() => setForm({ ...form, participants: form.participants.filter((x) => x.id !== p.id) })}>{p.name} ×</button></li>))}</ul>}
            </div>
            <input aria-label="Prizes" placeholder="Prizes 1st, 2nd…" className={input} value={form.prizes} onChange={(e) => setForm({ ...form, prizes: e.target.value })} />
            <button className={btn} type="submit">Create</button>
          </form>
        </Panel>
      )}
      <Panel title="Contests">
        {contests.length === 0 && <p className="text-sm text-slate-500">No contests yet.</p>}
        <ul className="divide-y divide-slate-100 text-sm">
          {contests.map((c) => (
            <li key={c.id} className="flex items-center gap-2 py-2">
              <span className="font-medium">{c.name}</span>
              <span className="text-xs text-slate-500">{c.metric} · {c.period_start} → {c.period_end}</span>
              <button className={`${btnLight} ml-auto`} onClick={() => open(c)}>Leaderboard</button>
            </li>
          ))}
        </ul>
      </Panel>
      {selected && board && (
        <Panel title={`Leaderboard — ${selected.name}`} actions={canManage ? (
          <button className={btn} onClick={() => salesOps.proposePayouts(selected.id).then(() => open(selected)).catch((e) => setError(errText(e)))}>
            Calculate payouts
          </button>) : undefined}>
          <ol className="text-sm">
            {board.map((r, i) => (
              <li key={r.rep_key || `anon-${i}`} className="flex gap-3 border-t border-slate-100 py-1">
                <span className="w-6 font-semibold">#{r.rank}</span><span>{r.rep_label}</span>
                <span className="ml-auto">{r.value ?? '—'}</span>
                {!r.value_complete && <span className="text-xs text-amber-700">incomplete data</span>}
              </li>
            ))}
          </ol>
          {canManage && payouts.length > 0 && (
            <div className="mt-3">
              <h3 className="text-sm font-semibold">Payout records (need a second approver)</h3>
              {payouts.map((p) => (
                <div key={p.id} className="flex items-center gap-2 border-t border-slate-100 py-1 text-sm">
                  <span>{p.participant}</span><span>${p.amount}</span><span className="text-xs text-slate-500">{p.basis}</span>
                  <span className="ml-auto text-xs">{p.status}</span>
                  {p.status === 'pending_approval' && (<>
                    <button className={btnLight} onClick={() => decide(p, 'approve')}>Approve</button>
                    <button className={btnLight} onClick={() => decide(p, 'reject')}>Reject</button>
                  </>)}
                </div>
              ))}
            </div>
          )}
        </Panel>
      )}
    </div>
  );
}

// ── Order queue ──────────────────────────────────────────────────────────────

export function CheckSummary({ check }: { check: QueueOrder['check_result'] }) {
  if (!check) return <span className="text-xs text-slate-500">Not checked yet</span>;
  const verdict = checkBadge(check.verdict);
  return (
    <div className="text-xs">
      <span className={`rounded px-1.5 py-0.5 font-semibold ${verdict.className}`}>{check.verdict === 'ok' ? 'OK to ship' : verdict.text}</span>
      <ul className="mt-1 space-y-0.5">
        <li>Customer licence: <b className={checkBadge(check.customer_license.status).className}>{checkBadge(check.customer_license.status).text}</b> — {check.customer_license.message}</li>
        {check.lines.map((line) => Object.entries(line.checks).map(([name, c]) => (
          <li key={`${line.sku}-${name}`}>{line.sku} {name.replace('_', ' ')}: <b className={checkBadge(c.status).className}>{checkBadge(c.status).text}</b> — {c.message}</li>
        )))}
      </ul>
    </div>
  );
}

/** The customer's own state. Empty when QuickBooks has none, so a person chooses it. */
const shipTo = (c: CustomerChoice | null, before: string) => (c ? stateCode(c.state) : before);

type EditLine = { sku: string; qty: string; unit_price: string };

/** A person confirms an emailed order's details; only then can it be checked. */
export function ConfirmOrderForm({ order, onSubmit }: { order: QueueOrder; onSubmit: (body: unknown) => void }) {
  const [account, setAccount] = useState({ account_ref: order.account_ref, account_name: order.account_name, ship_state: order.ship_state });
  const [lines, setLines] = useState<EditLine[]>(
    order.lines.length
      ? order.lines.map((l) => ({ sku: l.sku, qty: l.qty, unit_price: l.unit_price ?? '' }))
      : [{ sku: '', qty: '', unit_price: '' }],
  );
  const setLine = (i: number, patch: Partial<EditLine>) => setLines(lines.map((l, j) => (j === i ? { ...l, ...patch } : l)));
  const submit = (e: FormEvent) => {
    e.preventDefault();
    onSubmit({
      account_ref: account.account_ref.trim(), account_name: account.account_name.trim(),
      ship_state: account.ship_state.trim().toUpperCase(),
      lines: lines.filter((l) => l.sku.trim()).map((l) => ({ sku: l.sku.trim(), qty: l.qty.trim(), unit_price: l.unit_price.trim() || null })),
    });
  };
  return (
    <form onSubmit={submit} aria-label="Confirm order" className="mt-2 space-y-2 rounded-lg border border-amber-200 bg-amber-50 p-2 text-sm">
      <div className="flex flex-wrap gap-2">
        <CustomerPicker label="Confirm customer" required value={account.account_ref} valueName={account.account_name || undefined}
          onPick={(c) => setAccount({ account_ref: c?.id ?? '', account_name: c?.name ?? '', ship_state: shipTo(c, account.ship_state) })} />
        <StatePicker label="Confirm ship state" required value={account.ship_state.toUpperCase()} onPick={(s) => setAccount({ ...account, ship_state: s?.id ?? '' })} />
      </div>
      {lines.map((l, i) => (
        <div key={i} className="flex flex-wrap gap-2">
          <ProductPicker label={`Line ${i + 1} product`} value={l.sku} onPick={(p) => setLine(i, { sku: p?.id ?? '' })} />
          <input aria-label={`Line ${i + 1} cases`} placeholder="Cases" className={`${input} w-20`} value={l.qty} onChange={(e) => setLine(i, { qty: e.target.value })} />
          <input aria-label={`Line ${i + 1} price`} placeholder="Price/case" className={`${input} w-24`} value={l.unit_price} onChange={(e) => setLine(i, { unit_price: e.target.value })} />
          <button type="button" className={btnLight} onClick={() => setLines(lines.filter((_, j) => j !== i))}>Remove</button>
        </div>
      ))}
      <div className="flex gap-2">
        <button type="button" className={btnLight} onClick={() => setLines([...lines, { sku: '', qty: '', unit_price: '' }])}>Add line</button>
        <button type="submit" className={btn}>Confirm details</button>
      </div>
    </form>
  );
}

/** Approval collects the delivery details Delivery Planning needs to route the order. */
export function ApproveOrderForm({ onSubmit }: { onSubmit: (body: Record<string, unknown>) => void }) {
  const [d, setD] = useState({ delivery_date: today(), delivery_zone: '', delivery_address: '', lat: '', lng: '' });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    const body: Record<string, unknown> = { status: 'approved', delivery_date: d.delivery_date };
    if (d.delivery_zone.trim()) body.delivery_zone = d.delivery_zone.trim();
    if (d.delivery_address.trim()) body.delivery_address = d.delivery_address.trim();
    if (d.lat.trim() && d.lng.trim()) { body.lat = d.lat.trim(); body.lng = d.lng.trim(); }
    onSubmit(body);
  };
  return (
    <form onSubmit={submit} aria-label="Approve and schedule" className="mt-2 flex flex-wrap gap-2 rounded-lg border border-emerald-200 bg-emerald-50 p-2 text-sm">
      <input aria-label="Delivery date" type="date" required className={input} value={d.delivery_date} onChange={(e) => setD({ ...d, delivery_date: e.target.value })} />
      <input aria-label="Delivery zone" placeholder="Zone (blank = ship state)" className={input} value={d.delivery_zone} onChange={(e) => setD({ ...d, delivery_zone: e.target.value })} />
      <input aria-label="Delivery address" placeholder="Address" className={`${input} w-56`} value={d.delivery_address} onChange={(e) => setD({ ...d, delivery_address: e.target.value })} />
      <input aria-label="Latitude" placeholder="Lat" className={`${input} w-24`} value={d.lat} onChange={(e) => setD({ ...d, lat: e.target.value })} />
      <input aria-label="Longitude" placeholder="Lng" className={`${input} w-24`} value={d.lng} onChange={(e) => setD({ ...d, lng: e.target.value })} />
      <button type="submit" className={btn}>Approve</button>
      <p className="w-full text-xs text-slate-600">Without latitude/longitude the stop is listed as unrouted on the route plan.</p>
    </form>
  );
}

const isChannel = (value: string): value is OrderChannel => (ORDER_CHANNELS as readonly string[]).includes(value);

/** Channel picker; the empty option means "unassigned". */
export function ChannelSelect({ value, onChange, label }: {
  value: OrderChannel | '' | null | undefined; onChange: (channel: OrderChannel | null) => void; label: string;
}) {
  const { t } = useT();
  return (
    <select aria-label={label} className={input} value={value ?? ''}
      onChange={(e) => onChange(isChannel(e.target.value) ? e.target.value : null)}>
      <option value="">{t('salesChannel.unassigned')}</option>
      {ORDER_CHANNELS.map((c) => <option key={c} value={c}>{t(`salesChannel.${c}`)}</option>)}
    </select>
  );
}

/** Order value per channel. Amounts are exact decimal strings from the server, shown as-is. */
export function ChannelBreakdown({ summary, failed }: { summary: ChannelSummary | null; failed?: boolean }) {
  const { t } = useT();
  if (failed) return <p className="text-sm text-amber-800">{t('salesChannel.unavailable')}</p>;
  if (!summary) return null;
  if (summary.channels.length === 0) return <p className="text-sm text-slate-500">{t('salesChannel.empty')}</p>;
  const name = (row: ChannelRow) => t(`salesChannel.${row.channel}`);
  return (
    <div>
      <table className="w-full text-left text-sm" aria-label={t('salesChannel.title')}>
        <thead><tr className="text-xs text-slate-500">
          <th>{t('salesChannel.label')}</th><th>{t('salesChannel.orders')}</th>
          <th>{t('salesChannel.value')}</th><th>{t('salesChannel.share')}</th>
        </tr></thead>
        <tbody>
          {summary.channels.map((row) => (
            <tr key={row.channel} className="border-t border-slate-100">
              <td>{name(row)}</td><td>{row.orders}</td>
              <td>${row.value}{!row.value_complete && <span className="text-amber-700"> *</span>}</td>
              <td>{row.share_pct === null ? '—' : `${row.share_pct}%`}</td>
            </tr>
          ))}
          <tr className="border-t font-semibold">
            <td>{t('salesChannel.total')}</td><td>{summary.total_orders}</td><td>${summary.total_value}</td><td />
          </tr>
        </tbody>
      </table>
      {!summary.value_complete && (
        <p className="mt-1 text-xs text-amber-700">* {t('salesChannel.unpriced', {
          count: summary.channels.reduce((n, r) => n + r.unpriced_lines, 0) })}</p>
      )}
      <p className="mt-1 text-xs text-slate-500">{t('salesChannel.basis')}</p>
    </div>
  );
}

function OrdersTab({ desk, canApprove }: { desk: boolean; canApprove: boolean }) {
  const { t } = useT();
  const [orders, setOrders] = useState<QueueOrder[]>([]);
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [error, setError] = useState<string | null>(null);
  const [form, setForm] = useState<{ account_ref: string; account_name: string; ship_state: string; sku: string; qty: string;
    unit_price: string; channel: OrderChannel | '' }>({ account_ref: '', account_name: '', ship_state: '', sku: '', qty: '', unit_price: '', channel: '' });
  const [approving, setApproving] = useState<string | null>(null);
  const [summary, setSummary] = useState<ChannelSummary | null>(null);
  const [summaryFailed, setSummaryFailed] = useState(false);
  const load = useCallback(() => {
    salesOps.orders().then((r) => { setOrders(r.orders); setCounts(r.counts); }).catch((e) => setError(errText(e)));
    salesOps.byChannel()
      .then((r) => {
        const ok = Array.isArray(r?.channels);
        setSummary(ok ? r : null); setSummaryFailed(!ok);
      })
      .catch(() => { setSummary(null); setSummaryFailed(true); });
  }, []);
  useEffect(() => { load(); }, [load]);
  const run = (p: Promise<unknown>) => { setError(null); p.then(load).catch((e) => setError(errText(e))); };
  const add = (e: FormEvent) => {
    e.preventDefault();
    run(salesOps.addOrder({
      source: 'phone', source_ref: `ui-${Date.now()}`, account_ref: form.account_ref, account_name: form.account_name,
      ship_state: form.ship_state.toUpperCase(),
      lines: [{ sku: form.sku, qty: form.qty, unit_price: form.unit_price || null }],
      ...(form.channel ? { channel: form.channel } : {}),
    }));
  };
  return (
    <div className="space-y-4">
      <Notice error={error} />
      <div className="flex flex-wrap gap-2 text-xs">
        {Object.entries(counts).map(([s, n]) => <span key={s} className="rounded-full bg-slate-100 px-2 py-0.5">{s}: {n}</span>)}
      </div>
      {desk && (<Panel title="Add a phone or manual order">
        <form onSubmit={add} className="flex flex-wrap gap-2 text-sm">
          <CustomerPicker required value={form.account_ref} valueName={form.account_name}
            onPick={(c) => setForm({ ...form, account_ref: c?.id ?? '', account_name: c?.name ?? '', ship_state: shipTo(c, form.ship_state) })} />
          <StatePicker label="Ship state" value={form.ship_state} onPick={(s) => setForm({ ...form, ship_state: s?.id ?? '' })} />
          <ProductPicker required value={form.sku} onPick={(p) => setForm({ ...form, sku: p?.id ?? '' })} />
          <input aria-label="Cases" placeholder="Cases" className={`${input} w-20`} value={form.qty} onChange={(e) => setForm({ ...form, qty: e.target.value })} />
          <input aria-label="Price per case" placeholder="Price/case" className={`${input} w-24`} value={form.unit_price} onChange={(e) => setForm({ ...form, unit_price: e.target.value })} />
          <ChannelSelect label={t('salesChannel.choose')} value={form.channel} onChange={(c) => setForm({ ...form, channel: c ?? '' })} />
          <button className={btn} type="submit">Add</button>
        </form>
      </Panel>)}
      <Panel title={t('salesChannel.title')}>
        <ChannelBreakdown summary={summary} failed={summaryFailed} />
      </Panel>
      <Panel title="Queue">
        {orders.length === 0 && <p className="text-sm text-slate-500">No orders in the queue.</p>}
        <ul className="divide-y divide-slate-100">
          {orders.map((o) => (
            <li key={o.id} className="py-3 text-sm">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{o.account_name || o.account_ref || 'Unknown account'}</span>
                <span className="rounded bg-slate-100 px-1.5 text-xs">{o.source}</span>
                <span className="rounded bg-blue-50 px-1.5 text-xs text-blue-700">{o.status}</span>
                {o.status !== 'cancelled' && (
                  <ChannelSelect label={`${t('salesChannel.label')}: ${o.account_name || o.account_ref || o.id}`}
                    value={o.channel} onChange={(c) => run(salesOps.setChannel(o.id, c))} />
                )}
                {o.hold_reason && <span className="text-xs text-amber-700">{o.hold_reason}</span>}
                <span className="text-xs text-slate-500">{o.lines.map((l) => `${l.qty}× ${l.sku}`).join(', ')}</span>
                {desk && (
                  <span className="ml-auto flex gap-1">
                    {['new', 'checked', 'on_hold'].includes(o.status) && <button className={btnLight} onClick={() => run(salesOps.checkOrder(o.id))}>Check before ship</button>}
                    {canApprove && o.status === 'checked' && o.check_result?.verdict === 'ok' && (
                      <button className={btn} onClick={() => setApproving(approving === o.id ? null : o.id)}>Approve…</button>)}
                    {!['delivered', 'cancelled', 'shipped'].includes(o.status) && (
                      <button className={btnLight} onClick={() => run(salesOps.setStatus(o.id, { status: 'cancelled' }))}>Cancel</button>)}
                  </span>
                )}
              </div>
              {o.status === 'needs_review' && o.match_result && (
                <p className="mt-1 text-xs text-amber-800">{desk ? 'Waiting in Order Entry. Review it there.' : 'Order entry is reviewing it.'}</p>
              )}
              {o.status === 'needs_review' && !o.match_result && (<>
                <p className="mt-1 text-xs text-amber-800">Read from {o.source}: confirm the account, items and quantities before checking. {o.intake_warnings.join(' ')}</p>
                {desk && <ConfirmOrderForm order={o} onSubmit={(body) => run(salesOps.confirmOrder(o.id, body))} />}
              </>)}
              {desk && canApprove && approving === o.id && o.status === 'checked' && (
                <ApproveOrderForm onSubmit={(body) => { setApproving(null); run(salesOps.setStatus(o.id, body)); }} />
              )}
              {o.raw_excerpt && (
                <details className="mt-1 text-xs text-slate-500"><summary>Original message (untrusted text)</summary>
                  <pre className="whitespace-pre-wrap">{o.raw_excerpt}</pre></details>
              )}
              <div className="mt-1"><CheckSummary check={o.check_result} /></div>
            </li>
          ))}
        </ul>
      </Panel>
    </div>
  );
}

// ── Delivery ─────────────────────────────────────────────────────────────────

function DeliveryTab() {
  const [day, setDay] = useState(today());
  const [plans, setPlans] = useState<DeliveryPlan[]>([]);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => {
    setError(null);
    salesOps.plan(day).then((r) => setPlans(r.plans)).catch((e) => setError(errText(e)));
  }, [day]);
  useEffect(() => { load(); }, [load]);
  return (
    <div className="space-y-4">
      <label className="text-sm">Delivery date <input aria-label="Delivery date" type="date" className={input} value={day} onChange={(e) => setDay(e.target.value)} /></label>
      <Notice error={error} />
      {plans.length === 0 && <p className="text-sm text-slate-500">No approved orders for this date.</p>}
      {plans.map((p) => (
        <Panel key={p.zone} title={`Zone ${p.zone} — ${p.total_km} km`} actions={
          <button className={btn} onClick={() => salesOps.savePlan(day, p.zone).then(load).catch((e) => setError(errText(e)))}>Save route</button>}>
          <ol className="list-decimal pl-5 text-sm">
            {p.stops.map((s) => <li key={s.order_id}>{s.account_name || s.order_id} <span className="text-xs text-slate-500">({s.leg_km} km)</span></li>)}
          </ol>
          {p.unrouted.length > 0 && <p className="mt-2 text-xs text-amber-700">{p.unrouted.length} stop(s) have no location and were not routed.</p>}
          <p className="mt-2 text-xs text-slate-500">{p.caveat}</p>
        </Panel>
      ))}
    </div>
  );
}

// ── Customer service ─────────────────────────────────────────────────────────

const NEW_RETURN = { return_ref: '', account_ref: '', account_name: '', sku: '', lot_code: '', cases: '', credit_amount: '', reason: '', return_date: '' };

/** Records a return so patterns show up. It does not move stock or give credit. */
function LogReturn({ onSaved, onError }: { onSaved: () => void; onError: (m: string) => void }) {
  const [r, setR] = useState(NEW_RETURN);
  const [message, setMessage] = useState<string | null>(null);
  const field = (key: keyof typeof NEW_RETURN, label: string, required = false, type = 'text') => (
    <label className="text-xs text-slate-600">{label}<br /><input required={required} type={type} className={input} value={r[key]} onChange={(e) => setR({ ...r, [key]: e.target.value })} /></label>
  );
  return (
    <Panel title="Log a return">
      <form className="flex flex-wrap items-end gap-2 text-sm" onSubmit={(e) => {
        e.preventDefault(); setMessage(null);
        salesOps.logReturn({ ...r, credit_amount: r.credit_amount || null }).then(() => { setR(NEW_RETURN); setMessage('Return saved. Stock and customer credit were not changed.'); onSaved(); }).catch((err) => onError(errText(err)));
      }}>
        {field('return_ref', 'Return number', true)}<div className="text-xs text-slate-600">Customer<CustomerPicker required value={r.account_ref} valueName={r.account_name} onPick={(c) => setR({ ...r, account_ref: c?.id ?? '', account_name: c?.name ?? '' })} /></div>
        <div className="text-xs text-slate-600">Product<ProductPicker required value={r.sku} onPick={(p) => setR({ ...r, sku: p?.id ?? '' })} /></div>
        {field('cases', 'Cases', true)}{field('return_date', 'Date', true, 'date')}{field('lot_code', 'Lot')}{field('credit_amount', 'Credit given ($)')}{field('reason', 'Why')}
        <button className={btn} type="submit">Save return</button>
      </form>
      {message && <p role="status" className="mt-2 text-sm text-emerald-700">{message}</p>}
    </Panel>
  );
}

function ServiceTab({ desk }: { desk: boolean }) {
  const [analytics, setAnalytics] = useState<ReturnsAnalytics | null>(null);
  const [question, setQuestion] = useState('');
  const [answer, setAnswer] = useState<string | null>(null);
  const [issue, setIssue] = useState({ account_ref: '', account_name: '', to_email: '', issue_type: 'quality', details: '' });
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (desk) salesOps.returnsAnalytics().then(setAnalytics).catch((e) => setError(errText(e)));
  }, [desk]);
  return (
    <div className="space-y-4">
      <Notice error={error} />
      <Panel title="Where is my order?">
        <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); salesOps.whereIsMyOrder(question).then((r) => setAnswer(r.answer)).catch((err) => setError(errText(err))); }}>
          <input aria-label="Order or account" placeholder="Account name, order number or SKU" className={`${input} flex-1`} value={question} onChange={(e) => setQuestion(e.target.value)} />
          <button className={btn} type="submit">Ask</button>
        </form>
        {answer && <p className="mt-2 text-sm">{answer}</p>}
      </Panel>
      <Panel title="Customer issue → drafted reply (waits for approval)">
        <form className="flex flex-wrap gap-2 text-sm" onSubmit={(e) => {
          e.preventDefault(); setMessage(null);
          salesOps.raiseIssue(issue).then(() => setMessage('Draft reply saved to the approval queue. Nothing was sent.')).catch((err) => setError(errText(err)));
        }}>
          <CustomerPicker label="Issue customer" required value={issue.account_ref} valueName={issue.account_name}
            onPick={(c) => setIssue({ ...issue, account_ref: c?.id ?? '', account_name: c?.name ?? '', to_email: c?.email ?? '' })} />
          <input aria-label="Customer email" placeholder="Customer email" className={input} value={issue.to_email} onChange={(e) => setIssue({ ...issue, to_email: e.target.value })} />
          <select aria-label="Issue type" className={input} value={issue.issue_type} onChange={(e) => setIssue({ ...issue, issue_type: e.target.value })}>
            {['quality', 'return', 'late_delivery', 'billing', 'other'].map((t) => <option key={t}>{t}</option>)}
          </select>
          <input aria-label="Details" placeholder="Details" className={`${input} flex-1`} value={issue.details} onChange={(e) => setIssue({ ...issue, details: e.target.value })} />
          <button className={btn} type="submit">Draft reply</button>
        </form>
        {message && <p className="mt-2 text-sm text-emerald-700">{message}</p>}
      </Panel>
      {desk && <LogReturn onSaved={() => salesOps.returnsAnalytics().then(setAnalytics).catch((e) => setError(errText(e)))} onError={setError} />}
      {desk && analytics && (
        <Panel title="Returns analytics">
          {analytics.flags.length > 0 && (
            <ul className="mb-3 space-y-1 text-sm">
              {analytics.flags.map((f, i) => (
                <li key={i} className="rounded bg-amber-50 px-2 py-1 text-amber-900">
                  <b>{f.type.replace(/_/g, ' ')}</b> — {f.sku ?? f.account_ref}: {f.why}
                </li>
              ))}
            </ul>
          )}
          <div className="grid gap-4 md:grid-cols-3 text-sm">
            <div><h3 className="font-semibold">By SKU</h3>{analytics.by_sku.map((r) => <div key={r.sku}>{r.sku}: {r.cases} cs{r.return_rate_pct ? ` (${r.return_rate_pct}%)` : ''}</div>)}</div>
            <div><h3 className="font-semibold">By account</h3>{analytics.by_account.map((r) => <div key={r.account_ref}>{r.account_name}: {r.returns}</div>)}</div>
            <div><h3 className="font-semibold">By reason</h3>{analytics.by_reason.map((r) => <div key={r.reason}>{r.reason}: {r.returns}</div>)}</div>
          </div>
          <p className="mt-2 text-xs text-slate-500">{analytics.basis}</p>
        </Panel>
      )}
    </div>
  );
}

// ── Account intelligence ─────────────────────────────────────────────────────

function AccountsTab() {
  const [dormant, setDormant] = useState<DormantAccount[]>([]);
  const [accountId, setAccountId] = useState('');
  const asked = useRef('');
  const [detail, setDetail] = useState<AccountExplain | null>(null);
  const [email, setEmail] = useState('');
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { salesOps.dormant().then((r) => setDormant(r.dormant)).catch((e) => setError(errText(e))); }, []);
  const explain = (id: string) => {
    setAccountId(id); setDetail(null); setError(null);
    asked.current = id; // a slow answer about an earlier customer is dropped
    salesOps.explain(id).then((d) => { if (asked.current === id) setDetail(d); }).catch((e) => { if (asked.current === id) setError(errText(e)); });
  };
  return (
    <div className="space-y-4">
      <Notice error={error} />
      <Panel title="Dormant accounts">
        {dormant.length === 0 && <p className="text-sm text-slate-500">No dormant accounts.</p>}
        <ul className="divide-y divide-slate-100 text-sm">
          {dormant.map((d) => (
            <li key={d.account_id} className="flex items-center gap-2 py-1.5">
              <span>{d.account_name}</span>
              <span className="text-xs text-slate-500">{d.days_since_order} days since last order{d.usual_cycle_days ? ` (usually every ${d.usual_cycle_days})` : ''}</span>
              <button className={`${btnLight} ml-auto`} onClick={() => { setEmail(''); explain(d.account_id); }}>Why? / ideas</button>
            </li>
          ))}
        </ul>
      </Panel>
      <div className="text-sm text-slate-700">See how a customer is doing
        <CustomerPicker value={accountId} valueName={detail?.explanation.account_name}
          onPick={(c) => { setEmail(c?.email ?? ''); if (c) explain(c.id); else { asked.current = ''; setAccountId(''); setDetail(null); } }} />
      </div>
      {detail && (
        <Panel title={detail.explanation.account_name}>
          <p className="text-sm">Last 90 days ${detail.explanation.recent.revenue} ({detail.explanation.recent.orders} orders) vs earlier ${detail.explanation.prior.revenue} ({detail.explanation.prior.orders} orders){detail.explanation.change_pct ? `, ${detail.explanation.change_pct}%` : ''}.</p>
          <ul className="mt-2 list-disc pl-5 text-sm">{detail.explanation.reasons.map((r) => <li key={r.code + r.text}>{r.text}</li>)}</ul>
          {(detail.suggestions.win_back.length > 0 || detail.suggestions.upsell.length > 0) && (
            <ul className="mt-2 list-disc pl-5 text-sm text-emerald-800">
              {[...detail.suggestions.win_back, ...detail.suggestions.upsell].map((s) => <li key={s.text}>{s.text}</li>)}
            </ul>
          )}
          <form className="mt-3 flex gap-2 text-sm" onSubmit={(e) => {
            e.preventDefault(); setMessage(null);
            salesOps.followUp(accountId, email).then(() => setMessage('Follow-up draft saved for approval. Nothing was sent.')).catch((err) => setError(errText(err)));
          }}>
            <input aria-label="Follow-up email" placeholder="Customer email" className={input} value={email} onChange={(e) => setEmail(e.target.value)} />
            <button className={btn} type="submit">Draft follow-up</button>
          </form>
          {message && <p className="mt-2 text-sm text-emerald-700">{message}</p>}
          <p className="mt-2 text-xs text-slate-500">Patterns from your invoices — confirm with the customer.</p>
        </Panel>
      )}
    </div>
  );
}

// ── Page ─────────────────────────────────────────────────────────────────────

export function SalesDesk() {
  useT();
  const { role, hasPermission } = useAuth();
  const desk = hasPermission('view_orders');
  const sales = hasPermission('view_own_accounts');
  const enters = hasPermission('enter_orders');
  const tabs = ALL_TABS.filter((t) => (t.id !== 'field' || ['owner', 'manager', 'sales_rep'].includes(role ?? '')) && (!t.desk || desk) && (!t.sales || sales) && (!t.entry || enters || role === 'sales_rep'));
  // The open tab is in the address, so Home and bookmarks can link to it.
  const [params, setParams] = useSearchParams();
  const active: TabId = (tabs.find((t) => t.id === params.get('tab')) ?? tabs[0])?.id ?? 'orders';
  const setActive = (next: TabId) => setParams({ tab: next }, { replace: true });
  return (
    <div className="flex h-full flex-col bg-slate-50">
      <div className="flex-shrink-0 border-b border-slate-100 bg-white px-4 py-4 sm:px-6">
        <h1 className="text-xl font-bold text-slate-900">{tl('Sales Desk', 'Mesa de ventas')}</h1>
        <p className="mt-0.5 text-sm text-slate-600">
          {role === 'sales_rep' ? tl('Your accounts, orders and contests.', 'Sus clientes, pedidos y concursos.') : tl('Reps, orders, deliveries and customer service.', 'Vendedores, pedidos, entregas y servicio al cliente.')}
        </p>
        <div role="tablist" className="mt-3 flex gap-1 overflow-x-auto sm:flex-wrap">
          {tabs.map((t) => (
            <button key={t.id} role="tab" aria-selected={active === t.id} onClick={() => setActive(t.id)}
              className={`min-h-9 shrink-0 rounded-lg px-3 text-sm font-medium transition-colors focus-visible:outline-2 focus-visible:outline-blue-600 ${active === t.id ? 'bg-blue-600 text-white shadow-sm' : 'text-slate-700 hover:bg-slate-100'}`}>
              {t.id === 'entry' && !enters ? tl('Send an order', 'Enviar un pedido') : tl(t.label, t.es)}
            </button>
          ))}
        </div>
      </div>
      <div className="flex-1 overflow-y-auto p-4 sm:p-6">
        {active === 'scorecards' && sales && <ScorecardsTab margins={role !== 'sales_rep'} />}
        {active === 'contests' && sales && <ContestsTab canManage={hasPermission('approve_actions')} />}
        {active === 'entry' && <OrderEntry />}
        {active === 'orders' && <OrdersTab desk={desk} canApprove={hasPermission('approve_actions')} />}
        {active === 'delivery' && desk && <DeliveryTab />}
        {active === 'service' && <ServiceTab desk={desk} />}
        {active === 'accounts' && sales && <AccountsTab />}
        {active === 'field' && sales && <FieldDesk view={params.get('view')} customer={params.get('customer')} />}
      </div>
    </div>
  );
}
