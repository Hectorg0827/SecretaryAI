import { Fragment, useCallback, useEffect, useState, type FormEvent } from 'react';
import clsx from 'clsx';
import { billBacks, errorText, money, type Claim, type ClaimStatus, type Ready } from '../lib/billBacks';
import { ClaimDetail } from './billbacks/ClaimDetail';
import { RequestsTab } from './billbacks/RequestsTab';
import { SuppliersTab } from './billbacks/SuppliersTab';
import { btn, btnLight, cell, Field, Grid, input, Notice, Panel, row, Tag } from './pricing/ui';

const STATUS: Record<ClaimStatus, { tone: 'green' | 'amber' | 'red' | 'slate'; text: string }> = {
  draft: { tone: 'amber', text: 'Not sent' }, sent: { tone: 'slate', text: 'Sent' }, approved: { tone: 'slate', text: 'Approved' }, disputed: { tone: 'red', text: 'Disputed' },
  part_paid: { tone: 'amber', text: 'Partly paid' }, paid: { tone: 'green', text: 'Paid' }, short_paid: { tone: 'amber', text: 'Paid short' }, cancelled: { tone: 'slate', text: 'Cancelled' },
};

function ReadyRow({ item, canEdit, busy, onBill, onSupplier, onAnswer }: {
  item: Ready; canEdit: boolean; busy: boolean; onBill: () => void; onSupplier: (name: string) => void; onAnswer: () => void;
}) {
  const [name, setName] = useState('');
  return (
    <li className="flex flex-wrap items-center gap-3 border-t border-slate-100 py-3 text-sm">
      <div className="min-w-0 flex-1 basis-60">
        <div className="font-medium text-slate-900">{item.name}{item.supplier_ref && ` · ${item.supplier_ref}`}</div>
        <div className="text-xs text-slate-600">{item.start_date} to {item.end_date}{item.cases && ` · ${item.cases} cases`}</div>
        {item.questions.map((q) => <div key={q} className="text-xs text-amber-400">{q}</div>)}{item.why && <div className="text-xs text-amber-400">{item.why}</div>}
      </div>
      {item.days_left !== null && item.ended && item.days_left <= 30 && <Tag tone={item.days_left <= 14 ? 'red' : 'amber'}>{item.days_left < 0 ? 'Deadline passed' : `${item.days_left} days left`}</Tag>}
      {item.amount && <span className="font-semibold tabular-nums text-slate-900">{money(item.amount)}</span>}
      {!item.ended && <Tag tone="slate">Still running</Tag>}
      {canEdit && item.can_bill && <button type="button" className={btn} disabled={busy} onClick={onBill}>Create bill back</button>}
      {canEdit && !item.supplier_ref && <><input aria-label={`Supplier for ${item.name}`} className={input} value={name} onChange={(e) => setName(e.target.value)} placeholder="Supplier name" /><button type="button" className={btnLight} disabled={!name.trim()} onClick={() => onSupplier(name)}>Save</button></>}
      {canEdit && item.supplier_ref && item.questions.length > 0 && !item.can_bill && <button type="button" className={btnLight} onClick={onAnswer}>Answer</button>}
    </li>
  );
}

function OtherPeriod({ onDone, onError }: { onDone: (c: Claim) => void; onError: (m: string) => void }) {
  const [f, setF] = useState({ supplier_ref: '', brand: '', title: '', start_date: '', end_date: '' });
  const field = (k: keyof typeof f) => ({ required: true, className: `${input} w-full`, value: f[k], onChange: (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value }) });
  const send = (e: FormEvent) => { e.preventDefault(); billBacks.create(f).then(onDone).catch((x) => onError(errorText(x))); };
  return (
    <form onSubmit={send} className="grid gap-3 rounded-xl border border-slate-200 bg-slate-50 p-4 sm:grid-cols-2 lg:grid-cols-5">
      <Field label="Supplier"><input {...field('supplier_ref')} maxLength={120} /></Field><Field label="Brand"><input {...field('brand')} maxLength={80} /></Field>
      <Field label="Name of the program"><input {...field('title')} maxLength={160} /></Field><Field label="From"><input type="date" {...field('start_date')} /></Field><Field label="To"><input type="date" {...field('end_date')} /></Field>
      <div><button type="submit" className={btn}>Create bill back</button></div>
    </form>
  );
}

function Claims({ onSuppliers }: { onSuppliers: () => void }) {
  const [data, setData] = useState<Awaited<ReturnType<typeof billBacks.list>> | null>(null);
  const [ready, setReady] = useState<Awaited<ReturnType<typeof billBacks.ready>> | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [other, setOther] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const loadClaims = useCallback(() => { billBacks.list().then(setData).catch((e) => setError(errorText(e))); }, []);
  const loadReady = useCallback(() => { billBacks.ready().then(setReady).catch((e) => setError(errorText(e))); }, []);
  useEffect(() => { loadClaims(); loadReady(); }, [loadClaims, loadReady]);
  const made = (c: Claim) => { setMessage(`${c.claim_number} is ready: ${money(c.claimed_amount)}. Check the letter and send it.`); setError(null); setOther(false); setOpen(c.id); loadClaims(); loadReady(); };
  const bill = (id: string) => { setBusy(true); setError(null); billBacks.create({ promotion_id: id }).then(made).catch((e) => setError(errorText(e))).finally(() => setBusy(false)); };
  return (
    <div className="space-y-4">
      <Notice error={error} message={message} />
      {data && <p className="text-sm text-slate-700">Suppliers owe you <strong className="text-slate-900">{money(data.owed)}</strong> on open bill backs{data.late > 0 && <>, and <span className="text-red-400">{data.late} {data.late === 1 ? 'is' : 'are'} late</span></>}.</p>}
      <Panel title="Ready to bill" actions={data?.can_edit && <button type="button" className={btnLight} onClick={() => setOther(!other)}>{other ? 'Close' : 'Bill another period'}</button>}>
        {other && <OtherPeriod onDone={made} onError={setError} />}
        {!ready && !error && <p role="status" className="text-sm text-slate-500">Adding up cases sold from QuickBooks…</p>}
        {ready && !ready.sales_read && <p className="text-sm text-amber-400">QuickBooks sales could not be read, so amounts are missing.</p>}
        {ready && ready.ready.length === 0 && <p className="text-sm text-slate-600">Nothing to bill. Promotions marked “paid by the supplier” show up here.</p>}
        <ul>{ready?.ready.map((r) => <ReadyRow key={r.promotion_id} item={r} canEdit={ready.can_edit} busy={busy} onBill={() => bill(r.promotion_id)} onAnswer={onSuppliers}
          onSupplier={(name) => billBacks.setSupplier(r.promotion_id, name).then(loadReady).catch((e) => setError(errorText(e)))} />)}</ul>
      </Panel>
      <Panel title="Bill backs">
        {data && data.claims.length === 0 && <p className="text-sm text-slate-600">No bill backs yet.</p>}
        {data && data.claims.length > 0 && (
          <Grid head={['Number', 'Supplier', 'For', 'Amount', 'Still owed', 'Pays by', 'Status', '']}>
            {data.claims.map((c) => (
              <Fragment key={c.id}>
                <tr className={row}><td className={`${cell} whitespace-nowrap`}>{c.claim_number}</td><td className={cell}>{c.supplier_ref}</td><td className={cell}>{c.title}</td><td className={cell}>{money(c.claimed_amount)}</td><td className={cell}>{c.status === 'cancelled' ? '—' : money(c.remaining)}</td>
                  <td className={cell}>{c.settlement_method === 'credit' ? 'Credit' : 'Check'}</td><td className={cell}><Tag tone={c.days_late ? 'red' : STATUS[c.status].tone}>{c.days_late ? `${c.days_late} ${c.days_late === 1 ? 'day' : 'days'} late` : STATUS[c.status].text}</Tag></td>
                  <td className={`${cell} text-right`}><button type="button" className="text-xs underline" aria-expanded={open === c.id} onClick={() => setOpen(open === c.id ? null : c.id)}>{open === c.id ? 'Close' : 'Open'}</button></td></tr>
                {open === c.id && <tr><td colSpan={8} className="bg-slate-50 p-3"><ClaimDetail id={c.id} canEdit={data.can_edit} canSettle={data.can_settle} onChanged={(m) => { setMessage(m); setError(null); loadClaims(); loadReady(); }} /></td></tr>}
              </Fragment>
            ))}
          </Grid>
        )}
      </Panel>
    </div>
  );
}

export function BillBacks() {
  const [tab, setTab] = useState<'claims' | 'requests' | 'suppliers'>('claims');
  return (
    <div className="h-full overflow-auto bg-slate-50">
      <div className="mx-auto max-w-7xl space-y-4 p-4 sm:p-6">
        <div><h1 className="text-xl font-bold text-slate-900">Bill Backs</h1>
          <p className="text-sm text-slate-600">What each supplier owes you for its promotions, from the cases you sold to the credit or check you received.</p></div>
        <div role="tablist" aria-label="Bill Backs" className="flex gap-1">
          {([['claims', 'Bill backs'], ['requests', 'New requests'], ['suppliers', 'Suppliers']] as const).map(([id, label]) => (
            <button key={id} type="button" role="tab" aria-selected={tab === id} onClick={() => setTab(id)} className={clsx('rounded-lg px-4 py-2 text-sm font-medium', tab === id ? 'bg-blue-600 text-white' : 'text-slate-600 hover:bg-slate-100')}>{label}</button>
          ))}
        </div>
        {tab === 'claims' && <Claims onSuppliers={() => setTab('suppliers')} />}
        {tab === 'requests' && <RequestsTab />}
        {tab === 'suppliers' && <SuppliersTab />}
      </div>
    </div>
  );
}
