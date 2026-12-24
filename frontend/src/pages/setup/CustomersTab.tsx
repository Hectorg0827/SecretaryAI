import { Fragment, useEffect, useState } from 'react';
import { CHANNELS, companySetup, errorText, type Channel, type Customer, type License } from '../../lib/companySetup';
import { btn, cell, Field, Grid, input, Notice, Panel, row, Tag } from '../pricing/ui';

const blank = (state: string | null): License => ({ state_code: (state ?? '').length === 2 ? state! : '', license_number: '', license_type: '', expiration_date: null, status: 'active' });

function Licenses({ customer, onError }: { customer: Customer; onError: (e: unknown) => void }) {
  const [list, setList] = useState<License[] | null>(null);
  const [l, setL] = useState<License>(blank(customer.state));
  useEffect(() => { companySetup.licenses(customer.id).then((r) => setList(r.licenses)).catch(onError); }, [customer.id]); // eslint-disable-line react-hooks/exhaustive-deps
  const save = () => companySetup.saveLicense(customer.id, l).then(() => companySetup.licenses(customer.id)).then((r) => { setList(r.licenses); setL(blank(customer.state)); }).catch(onError);
  return (
    <div className="space-y-2">
      {list?.length === 0 && <p className="text-sm text-slate-600">No license recorded.</p>}
      {list?.map((x) => <p key={`${x.state_code}-${x.license_number}`} className="text-sm text-slate-700">{x.state_code} {x.license_number} {x.license_type} · {x.expiration_date ? `expires ${x.expiration_date}` : 'no end date'} · {x.status}</p>)}
      <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); void save(); }}>
        <Field label="State"><input required maxLength={2} pattern="[A-Za-z]{2}" className={`${input} w-16 uppercase`} value={l.state_code} onChange={(e) => setL({ ...l, state_code: e.target.value.toUpperCase() })} /></Field>
        <Field label="License number"><input required maxLength={60} className={input} value={l.license_number} onChange={(e) => setL({ ...l, license_number: e.target.value })} /></Field>
        <Field label="Type"><input maxLength={60} className={input} value={l.license_type} onChange={(e) => setL({ ...l, license_type: e.target.value })} /></Field>
        <Field label="Expires"><input type="date" className={input} value={l.expiration_date ?? ''} onChange={(e) => setL({ ...l, expiration_date: e.target.value || null })} /></Field>
        <Field label="Status"><select className={input} value={l.status} onChange={(e) => setL({ ...l, status: e.target.value })}>{['active', 'expired', 'suspended', 'revoked'].map((s) => <option key={s} value={s}>{s[0].toUpperCase() + s.slice(1)}</option>)}</select></Field>
        <button type="submit" className={btn}>Save license</button>
      </form>
    </div>
  );
}

export function CustomersTab() {
  const [customers, setCustomers] = useState<Customer[] | null>(null);
  const [total, setTotal] = useState(0);
  const [channels, setChannels] = useState<Record<string, Channel>>({});
  const [filter, setFilter] = useState('');
  const [missing, setMissing] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  useEffect(() => {
    companySetup.customers().then((r) => { setCustomers(r.accounts); setTotal(r.total); }).catch((e) => setError(errorText(e)));
    companySetup.channels().then((r) => setChannels(r.channels)).catch((e) => setError(errorText(e)));
  }, []);
  const set = async (ids: string[], channel: Channel | null) => {
    setMessage(null); setError(null);
    let saved = 0;
    try {
      for (const id of ids) {
        await companySetup.setChannel(id, channel); saved += 1;
        setChannels((c) => { const next = { ...c }; if (channel) next[id] = channel; else delete next[id]; return next; });
      }
      if (ids.length > 1) { setMessage(`${saved} customers saved.`); setPicked(new Set()); }
    } catch (e) { setError(`${ids.length > 1 ? `${saved} of ${ids.length} were saved. ` : ''}${errorText(e)}`); }
  };
  const word = filter.trim().toLowerCase();
  const rows = (customers ?? []).filter((c) => (!word || c.name.toLowerCase().includes(word)) && (!missing || !channels[c.id]));
  const choose = (value: string, onChange: (c: Channel | null) => void, label: string) => <select aria-label={label} className={input} value={value} onChange={(e) => onChange((e.target.value || null) as Channel | null)}><option value="">Not set</option>{(Object.keys(CHANNELS) as Channel[]).map((c) => <option key={c} value={c}>{CHANNELS[c]}</option>)}</select>;
  return (
    <Panel title="What kind of customer is each one?">
      <div className="space-y-3">
        <Notice error={error} message={message} />
        <p className="text-sm text-slate-700">QuickBooks does not have this. Once set, Lola can compare bars, stores and chains, and warn you before an order goes to a customer whose license has expired.</p>
        <div className="flex flex-wrap items-end gap-3">
          <Field label="Find a customer"><input className={input} value={filter} onChange={(e) => setFilter(e.target.value)} /></Field>
          <label className="flex items-center gap-2 pb-2 text-sm text-slate-700"><input type="checkbox" checked={missing} onChange={(e) => setMissing(e.target.checked)} /> Only the ones not set</label>
          <button type="button" className="pb-2 text-xs underline text-slate-700" onClick={() => setPicked(new Set(rows.map((c) => c.id)))}>Select all {rows.length} shown</button>
          {picked.size > 0 && <Field label={`Set ${picked.size} selected to`}>{choose('', (c) => { if (c) void set([...picked], c); }, 'Set selected customers')}</Field>}
        </div>
        {!customers && !error && <p role="status" className="text-sm text-slate-500">Reading customers from QuickBooks…</p>}
        {customers && total > customers.length && <p className="text-xs text-amber-400">Showing the first {customers.length} of {total} customers.</p>}
        {rows.length > 0 && (
          <Grid head={[' ', 'Customer', 'State', 'Kind', '']}>{rows.slice(0, 200).map((c) => (
            <Fragment key={c.id}>
              <tr className={row}><td className={cell}><input type="checkbox" aria-label={`Select ${c.name}`} checked={picked.has(c.id)} onChange={() => setPicked((s) => { const n = new Set(s); if (!n.delete(c.id)) n.add(c.id); return n; })} /></td>
                <td className={cell}>{c.name}</td><td className={cell}>{c.state ?? '—'}</td><td className={cell}>{choose(channels[c.id] ?? '', (x) => void set([c.id], x), `Kind of ${c.name}`)}</td>
                <td className={cell}><button type="button" className="text-xs underline" onClick={() => setOpen(open === c.id ? null : c.id)}>Licenses</button></td></tr>
              {open === c.id && <tr><td colSpan={5} className="bg-slate-50 p-3"><Licenses customer={c} onError={(e) => setError(errorText(e))} /></td></tr>}
            </Fragment>))}</Grid>
        )}
        {rows.length > 200 && <Tag tone="slate">Showing 200 of {rows.length}. Use Find.</Tag>}
      </div>
    </Panel>
  );
}
