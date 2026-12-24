import { useCallback, useEffect, useState } from 'react';
import { billBacks, errorText, paysText, type PastedSuppliers, type Supplier } from '../../lib/billBacks';
import { btn, btnLight, cell, Field, Grid, input, Notice, Panel, row, Tag } from '../pricing/ui';
import { ArrangementForm } from './ArrangementForm';

const by = (m: Supplier['settlement_method']) => (m === 'credit' ? 'Credit' : m === 'check' ? 'Check' : '—');

function PasteMany({ onDone, onCancel }: { onDone: (m: string) => void; onCancel: () => void }) {
  const [text, setText] = useState('');
  const [seen, setSeen] = useState<PastedSuppliers | null>(null);
  const [error, setError] = useState<string | null>(null);
  const read = (save: boolean) => billBacks.paste(text, save).then((r) => { setError(null); if (save) onDone(`${r.saved} suppliers saved.`); else setSeen(r); }).catch((e) => setError(errorText(e)));
  return (
    <div className="space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-4">
      <h3 className="text-sm font-semibold text-slate-900">Paste from Excel</h3>
      <Notice error={error} />
      {!seen && (
        <>
          <p className="text-sm text-slate-700">Copy your cells with the titles. Titles it understands, in English or Spanish: Supplier, Credit or check, Per case, % of promotion, % of sales, Claim deadline, Pay days, Contact, Email.</p>
          <textarea aria-label="Pasted suppliers" rows={5} className={`${input} w-full`} value={text} onChange={(e) => setText(e.target.value)} />
        </>
      )}
      {seen && (
        <>
          <Grid head={['Supplier', 'Pays by', 'What it pays', 'Days to claim', 'Contact']}>
            {seen.rows.map((r) => <tr key={r.supplier_ref} className={row}><td className={cell}>{r.supplier_ref}</td><td className={cell}>{by(r.settlement_method)}</td><td className={cell}>{paysText(r) ?? '—'}</td><td className={cell}>{r.claim_deadline_days ?? '—'}</td><td className={cell}>{r.contact_name ?? r.contact_email ?? '—'}</td></tr>)}
          </Grid>
          {seen.problems.map((p) => <p key={`${p.row}-${p.reason}`} className="text-xs text-amber-400">Row {p.row}: {p.reason}.</p>)}
        </>
      )}
      <div className="flex gap-2">
        {seen ? <button type="button" className={btn} onClick={() => read(true)}>Save {seen.rows.length} suppliers</button> : <button type="button" className={btn} disabled={text.trim().length < 3} onClick={() => read(false)}>Read these cells</button>}
        <button type="button" className={btnLight} onClick={() => (seen ? setSeen(null) : onCancel())}>{seen ? 'Back' : 'Cancel'}</button>
      </div>
    </div>
  );
}

export function SuppliersTab() {
  const [data, setData] = useState<{ suppliers: Supplier[]; quickbooks_read: boolean; can_edit: boolean } | null>(null);
  const [mode, setMode] = useState<'add' | 'paste' | null>(null);
  const [open, setOpen] = useState<string[] | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [filter, setFilter] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const load = useCallback(() => { billBacks.suppliers().then(setData).catch((e) => setError(errorText(e))); }, []);
  useEffect(() => { load(); }, [load]);
  const done = (m: string) => { setMessage(m); setError(null); setMode(null); setOpen(null); setPicked(new Set()); load(); };
  const word = filter.trim().toLowerCase();
  const rows = (data?.suppliers ?? []).filter((s) => !word || s.supplier_ref.toLowerCase().includes(word));
  return (
    <Panel title="How each supplier pays" actions={data?.can_edit && (
      <><button type="button" className={btn} onClick={() => { setMode('add'); setOpen(null); }}>Add a supplier</button>
        <button type="button" className={btnLight} onClick={() => { setMode('paste'); setOpen(null); }}>Paste from Excel</button>
        <button type="button" className={btnLight} disabled={picked.size === 0} onClick={() => { setOpen([...picked]); setMode(null); }}>Set for {picked.size || 'selected'}</button></>
    )}>
      <div className="space-y-3">
        <Notice error={error} message={message} />
        {mode === 'add' && <ArrangementForm names={[]} isNew onDone={done} onCancel={() => setMode(null)} />}
        {mode === 'paste' && <PasteMany onDone={done} onCancel={() => setMode(null)} />}
        {open && <ArrangementForm key={open.join('|')} names={open} supplier={open.length === 1 ? data?.suppliers.find((s) => s.supplier_ref === open[0]) : undefined} onDone={done} onCancel={() => setOpen(null)} />}
        {!data && !error && <p role="status" className="text-sm text-slate-500">Loading suppliers…</p>}
        {data && !data.quickbooks_read && <p className="text-xs text-amber-400">QuickBooks could not be read, so only suppliers saved here are listed.</p>}
        {data && data.suppliers.length === 0 && <p className="text-sm text-slate-600">No suppliers yet. Add one, or paste your list.</p>}
        {data && data.suppliers.length > 0 && (
          <>
            <Field label="Find a supplier"><input className={input} value={filter} onChange={(e) => setFilter(e.target.value)} /></Field>
            <Grid head={[' ', 'Supplier', 'Pays by', 'What it pays', 'Days to claim', '', '']}>
              {rows.slice(0, 200).map((s) => (
                <tr key={s.supplier_ref} className={row}>
                  <td className={cell}>{data.can_edit && <input type="checkbox" aria-label={`Select ${s.supplier_ref}`} checked={picked.has(s.supplier_ref)} onChange={() => setPicked((p) => { const n = new Set(p); if (!n.delete(s.supplier_ref)) n.add(s.supplier_ref); return n; })} />}</td>
                  <td className={`${cell} font-medium`}>{s.supplier_ref}</td>
                  <td className={cell}>{by(s.settlement_method)}</td><td className={cell}>{paysText(s) ?? '—'}</td><td className={cell}>{s.claim_deadline_days ?? '—'}</td>
                  <td className={cell}>{s.no_bill_backs ? <Tag tone="slate">No bill backs</Tag> : s.ready ? <Tag tone="green">Ready</Tag> : <span title={s.questions.join(' ')}><Tag tone={s.has_promotions ? 'red' : 'amber'}>Needs answers</Tag></span>}</td>
                  <td className={`${cell} text-right`}>{data.can_edit && <button type="button" className="text-xs underline" onClick={() => { setOpen([s.supplier_ref]); setMode(null); }}>{s.saved ? 'Change' : 'Set up'}</button>}</td>
                </tr>
              ))}
            </Grid>
            {rows.length > 200 && <p className="text-xs text-slate-500">Showing 200 of {rows.length}. Use Find to narrow the list.</p>}
          </>
        )}
      </div>
    </Panel>
  );
}
