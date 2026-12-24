import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { CollectionsPanel } from './CollectionsPanel';

/** Read-only finance planning: AP, 13-week cash, margins and brand P&L.
 *  Amounts arrive as exact decimal strings and are shown as-is (no float math). */

type Tab = 'collections' | 'ap' | 'cash' | 'margins' | 'brand';
type Json = Record<string, unknown>;

const TABS: Array<{ id: Tab; label: string }> = [
  { id: 'ap', label: 'Bills to pay' },
  { id: 'collections', label: 'Money to collect' },
  { id: 'cash', label: 'Cash forecast' },
  { id: 'margins', label: 'Margins' },
  { id: 'brand', label: 'Brand P&L' },
];
const DIMENSIONS = ['brand', 'sku', 'account', 'rep', 'territory'] as const;

function isoDaysAgo(days: number): string {
  const d = new Date();
  d.setDate(d.getDate() - days);
  return d.toISOString().slice(0, 10);
}

export function pathFor(tab: Tab, currency: string, dimension: string): string {
  const cur = currency ? `currency=${encodeURIComponent(currency)}` : '';
  const period = `start=${isoDaysAgo(89)}&end=${isoDaysAgo(0)}`;
  if (tab === 'ap') return `/api/finance/planning/ap?${cur}`;
  if (tab === 'cash') return `/api/finance/planning/cash-forecast?${cur}`;
  if (tab === 'margins') return `/api/finance/planning/margins?${period}&dimension=${dimension}&${cur}`;
  return `/api/finance/planning/brand-pnl?${period}&${cur}`;
}

const card = 'rounded-2xl border border-[#3d4a68] bg-[#151f35] p-5';
const th = 'px-3 py-2 text-left text-xs font-medium text-[#a7b6cf]';
const td = 'px-3 py-2 text-sm text-[#eff0fa]';

function Table({ columns, rows }: { columns: Array<[string, string]>; rows: Json[] }) {
  if (!rows.length) return <p className="text-sm text-[#a9b7cf]">Nothing to show.</p>;
  return <div className="overflow-x-auto"><table className="w-full">
    <thead><tr>{columns.map(([, label]) => <th key={label} className={th}>{label}</th>)}</tr></thead>
    <tbody>{rows.map((row, i) => <tr key={i} className="border-t border-[#2b3753]">
      {columns.map(([key]) => <td key={key} className={td}>{String(row[key] ?? '—')}</td>)}
    </tr>)}</tbody>
  </table></div>;
}

function Stat({ label, value }: { label: string; value: unknown }) {
  return <div><dt className="text-xs text-[#a7b6cf]">{label}</dt>
    <dd className="text-xl font-semibold text-white">{value == null ? '—' : String(value)}</dd></div>;
}

export function FinancePlanning() {
  const [tab, setTab] = useState<Tab>('ap');
  const [currency, setCurrency] = useState('');
  const [dimension, setDimension] = useState<string>('brand');
  const [data, setData] = useState<Json | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    let active = true;
    setData(null);
    setError(false);
    if (tab === 'collections') return undefined; // that view reads its own data
    api.get<Json>(pathFor(tab, currency, dimension))
      .then((r) => { if (active) setData(r); })
      .catch(() => { if (active) setError(true); });
    return () => { active = false; };
  }, [tab, currency, dimension]);

  const unavailable = data?.report_status === 'unavailable';
  const cur = String(data?.currency ?? '');

  return <div className="h-full overflow-y-auto bg-[#0e1527] p-5 text-[#eff0fa] md:p-8">
    <div className="mx-auto max-w-6xl space-y-6">
      <header>
        <h1 className="text-3xl font-semibold text-[#f5f2ff]">Lola · Finance Planning</h1>
        <p className="mt-2 text-sm text-[#a9b7cf]">Read-only views from your QuickBooks. Estimates, not certified statements.</p>
      </header>
      <div className="flex flex-wrap items-center gap-2" role="tablist">
        {TABS.map((t) => <button key={t.id} role="tab" aria-selected={tab === t.id} onClick={() => setTab(t.id)}
          className={`rounded-full px-4 py-1.5 text-sm ${tab === t.id ? 'bg-[#e9c787] text-[#0e1527]' : 'border border-[#3d4a68] text-[#cbd5e9]'}`}>{t.label}</button>)}
        <label className="ml-auto text-sm text-[#a9b7cf]">Currency{' '}
          <input aria-label="Currency" value={currency} maxLength={3} placeholder="USD"
            onChange={(e) => setCurrency(e.target.value.toUpperCase().replace(/[^A-Z]/g, ''))}
            className="w-16 rounded border border-[#3d4a68] bg-[#151f35] px-2 py-1 text-white" />
        </label>
        {tab === 'margins' && <select aria-label="Group by" value={dimension} onChange={(e) => setDimension(e.target.value)}
          className="rounded border border-[#3d4a68] bg-[#151f35] px-2 py-1 text-sm text-white">
          {DIMENSIONS.map((d) => <option key={d} value={d}>{d}</option>)}</select>}
      </div>

      {error && <div role="alert" className="rounded-xl border border-[#916a37] bg-[#3a2a24] p-4 text-[#fce7c2]">
        This finance view is unavailable or not part of your role. No zero balances are implied.
      </div>}
      {tab === 'collections' && <CollectionsPanel currency={currency} />}
      {!error && !data && tab !== 'collections' && <p role="status">Reading your QuickBooks…</p>}
      {unavailable && <p role="status" className={card}>
        Confirm your QuickBooks currency (type it above, or ask the owner to set it in Finance settings) to see amounts.
      </p>}

      {data && !unavailable && <>
        <p className="text-xs text-[#a6b4cf]">Source: {String(data.source_system)} · as of {String(data.as_of ?? data.end ?? '')} · {cur} · not reconciled to the ledger</p>

        {tab === 'ap' && <>
          <dl className={`${card} grid grid-cols-2 gap-4 md:grid-cols-4`}>
            <Stat label="Open bills" value={data.open_total} /><Stat label="Overdue" value={data.overdue_total} />
            <Stat label="Due this week" value={data.due_this_week_total} /><Stat label="Unapplied vendor credits" value={data.vendor_credits_available} />
          </dl>
          <section className={card} aria-label="Due this week"><h2 className="mb-3 font-semibold">Due this week</h2>
            <Table columns={[['due_date', 'Due'], ['vendor_name', 'Vendor'], ['category', 'Type'], ['balance', 'Amount']]} rows={(data.due_this_week as Json[]) ?? []} /></section>
          <section className={card} aria-label="Overdue bills"><h2 className="mb-3 font-semibold">Overdue</h2>
            <Table columns={[['days_overdue', 'Days late'], ['vendor_name', 'Vendor'], ['category', 'Type'], ['balance', 'Amount']]} rows={(data.overdue as Json[]) ?? []} /></section>
        </>}

        {tab === 'cash' && <>
          {Boolean(data.alert) && <div role="alert" className="rounded-xl border border-[#a64b4b] bg-[#3a2424] p-4 text-[#ffd9d9]">{String((data.alert as Json).message)}</div>}
          <dl className={`${card} grid grid-cols-2 gap-4 md:grid-cols-4`}>
            <Stat label="Opening cash" value={data.opening_cash} /><Stat label="Low-cash threshold" value={data.low_cash_threshold ?? 'not set'} />
            <Stat label="Lowest week" value={(data.lowest_week as Json | null)?.closing} /><Stat label="Doubtful (left out)" value={data.doubtful_total} />
          </dl>
          <section className={card} aria-label="13 weeks">
            <Table columns={[['week', 'Week'], ['week_start', 'Starts'], ['collections', 'Money in'], ['bills', 'Bills'], ['purchase_orders', 'POs'], ['closing', 'Closing']]} rows={(data.weeks as Json[]) ?? []} />
          </section>
          <ul className="list-disc pl-5 text-xs text-[#a9b7cf]">{((data.assumptions as string[]) ?? []).map((a) => <li key={a}>{a}</li>)}</ul>
        </>}

        {tab === 'margins' && <section className={card} aria-label="Margins">
          <Table columns={[['label', dimension], ['net_revenue', 'Net revenue'], ['credits_and_returns', 'Credits & returns'], ['gross_margin', 'Gross margin'], ['gross_margin_pct', 'Margin %'], ['cost_coverage_pct', 'Cost coverage %']]} rows={(data.rows as Json[]) ?? []} />
        </section>}

        {tab === 'brand' && <>
          <section className={card} aria-label="Brand P&L">
            <Table columns={[['brand', 'Brand'], ['net_revenue', 'Net revenue'], ['gross_margin', 'Gross margin'], ['allocated_costs', 'Allocated costs'], ['brand_profit', 'Brand profit']]} rows={(data.rows as Json[]) ?? []} />
          </section>
          <ul className="list-disc pl-5 text-xs text-[#a9b7cf]">
            {((data.explanations as Json[]) ?? []).map((e) => <li key={String(e.pool)}>{String(e.explanation)} ({String(e.amount)})</li>)}
            {((data.notes as string[]) ?? []).map((n) => <li key={n}>{n}</li>)}
          </ul>
        </>}
      </>}
    </div>
  </div>;
}
