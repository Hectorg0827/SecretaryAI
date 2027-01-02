import { useEffect, useRef, useState } from 'react';
import type { FormEvent } from 'react';
import { ArrowRight, FileCheck, Search, ShieldCheck, Plus, Download } from 'lucide-react';
import { complianceDepartmentApi as api, type MarketApplication, type MarketOptions,
  type MarketDecision, type MarketStatus, type CatalogReadiness, type RecallEvent } from '../../lib/complianceDepartmentApi';
import { useAuth } from '../../hooks/useAuth';

const input = 'w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900';
const primary = 'inline-flex items-center justify-center gap-2 rounded-lg bg-blue-700 px-4 py-2 text-sm font-semibold text-white hover:bg-blue-800 disabled:opacity-50';
const secondary = 'rounded-lg border border-slate-300 px-3 py-2 text-sm font-medium hover:bg-slate-50 disabled:opacity-50';
const labels: Record<MarketStatus, string> = {
  draft: 'Draft', ready_for_review: 'Awaiting review', signed_off: 'Signed off – not filed',
  submitted_externally: 'Submitted externally', accepted: 'Acceptance recorded', rejected: 'Rejected', void: 'Voided',
};
const readable = (s: string) => s.replace(/_/g, ' ');
const errorMessage = (err: unknown) => err instanceof Error ? err.message : 'Request failed. Try again.';
const safeLink = (url?: string) => { try { return url && new URL(url).protocol === 'https:' ? url : undefined; } catch { return undefined; } };
const transitions: Record<MarketStatus, MarketStatus[]> = {
  draft: ['ready_for_review', 'void'], ready_for_review: ['signed_off','draft','void'],
  signed_off: ['submitted_externally','void'], submitted_externally: ['accepted','rejected'],
  accepted: [], rejected: ['draft'], void: [],
};
const action: Partial<Record<MarketStatus, string>> = {
  ready_for_review: 'Send for review', signed_off: 'Sign off', draft: 'Return to draft',
  submitted_externally: 'Record submission', accepted: 'Record agency acceptance', rejected: 'Record rejection', void: 'Void application',
};

function downloadBrief(record: MarketApplication, options: MarketOptions) {
  const contents = [
    'LION BI — INTERSTATE APPLICATION PREPARATION BRIEF (NOT AN AGENCY FORM)',
    'Case: ' + record.id, 'Status: ' + labels[record.status],
    'Home: ' + record.home_state + '  Destination: ' + record.destination_state,
    'Proposed program: ' + readable(record.program), 'Category: ' + readable(record.category),
    'Intended activity: ' + record.activity,
    'Agency directory: ' + options.agency_directory,
    'Guidance: ' + (record.source_url || options.research_sources[record.destination_state] || 'Confirm official agency source'),
    ...(record.filing_route ? ['Agency handoff: ' + record.filing_route.url, ...record.filing_route.steps] : []),
    'Review notes: ' + (record.review_note || 'Not recorded'),
    '', 'Preparation checklist (confirm applicability against agency requirements):',
    ...Object.entries(options.checklist).map(([key, label]) => (record.checklist?.includes(key) ? '[x] ' : '[ ] ') + label),
    '', 'External submission reference: ' + (record.submitted_reference || 'Not recorded'),
    'Authorization number: ' + (record.authorization_number || 'Not recorded'),
    'Issued: ' + (record.issued_on || 'Not recorded'),
    'Expiry: ' + (record.expires_on || (record.no_expiry_attested ? 'No expiry attested' : 'Not recorded')),
    'Evidence: ' + (record.certificate_url || 'Not recorded'),
    '', 'No agency filing is transmitted. Confirm the official form, evidence, fees, eligibility, signatures, and other requirements with the regulator. Not authorization to sell or ship.',
  ].join('\n');
  const url = URL.createObjectURL(new Blob([contents], { type: 'text/plain;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url; link.download = 'market-access-' + record.destination_state + '-' + record.id + '.txt';
  document.body.appendChild(link); link.click(); link.remove();
  // Delay revocation until the browser has started downloading.
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function DecisionForm({ record, options, onSaved, approver }: {
  record: MarketApplication; options: MarketOptions; onSaved: (r: MarketApplication) => void; approver: boolean;
}) {
  const allowed = transitions[record.status].filter(s => approver || !['signed_off','accepted','rejected','void'].includes(s));
  const [target, setTarget] = useState<MarketStatus | ''>('');
  const [note, setNote] = useState('');
  const [source, setSource] = useState(record.source_url || '');
  const [checklist, setChecklist] = useState<string[]>([]);
  const [reference, setReference] = useState('');
  const [certificate, setCertificate] = useState('');
  const [issue, setIssue] = useState('');
  const [expiry, setExpiry] = useState('');
  const [perpetual, setPerpetual] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!target || busy) return;
    setBusy(true); setError('');
    const data: MarketDecision = { status: target, note };
    if (target === 'ready_for_review') Object.assign(data, { source_url: source, checklist });
    if (target === 'submitted_externally') data.external_reference = reference;
    if (target === 'accepted') Object.assign(data, { authorization_number: reference, certificate_url: certificate,
      issued_on: issue, expires_on: perpetual ? undefined : expiry, no_expiry_attested: perpetual });
    try { onSaved(await api.marketStatus(record.id, data)); }
    catch (err) { setError(errorMessage(err)); }
    finally { setBusy(false); }
  };
  if (!allowed.length) return <p className="text-sm text-slate-500">No additional actions available for your role or this status.</p>;
  return <form onSubmit={submit} className="space-y-3 border-t border-slate-200 pt-4">
    <label className="block text-sm font-medium">Next action
      <select className={input} required value={target} onChange={e => { setTarget(e.target.value as MarketStatus); setError(''); setReference(''); }}>
        <option value="">Choose action</option>{allowed.map(s => <option key={s} value={s}>{action[s]}</option>)}
      </select>
    </label>
    {target === 'ready_for_review' && <>
      <label className="block text-sm font-medium">Official agency guidance URL<input className={input} type="url" required value={source} onChange={e => setSource(e.target.value)} /></label>
      <fieldset className="space-y-2"><legend className="mb-2 text-sm font-semibold">Review checklist</legend>
        {Object.entries(options.checklist).map(([key,label]) => <label key={key} className="flex items-start gap-2 text-sm">
          <input type="checkbox" required checked={checklist.includes(key)} onChange={e => setChecklist(old => e.target.checked ? [...old,key] : old.filter(v => v !== key))} />{label}
        </label>)}
      </fieldset>
    </>}
    {target === 'signed_off' && <p className="rounded-lg bg-amber-50 p-3 text-sm text-amber-900">Confirm the exact agency requirements and reviewed materials. Sign-off is not filing or legal authorization.</p>}
    {target === 'submitted_externally' && <><p className="text-sm text-slate-600">Submit through the official agency first. Lion BI does not transmit the application.</p>
      <label className="block text-sm font-medium">Agency submission reference<input className={input} required maxLength={200} value={reference} onChange={e => setReference(e.target.value)} /></label></>}
    {target === 'accepted' && <>
      <label className="block text-sm font-medium">Authorization number<input className={input} required maxLength={200} value={reference} onChange={e => setReference(e.target.value)} /></label>
      <label className="block text-sm font-medium">Authorization evidence HTTPS URL<input className={input} type="url" required value={certificate} onChange={e => setCertificate(e.target.value)} /></label>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="text-sm font-medium">Issued on<input className={input} required type="date" value={issue} onChange={e => setIssue(e.target.value)} /></label>
        <label className="text-sm font-medium">Expires on<input className={input} required={!perpetual} disabled={perpetual} type="date" value={expiry} min={issue || undefined} onChange={e => setExpiry(e.target.value)} /></label>
      </div>
      <label className="flex gap-2 text-sm"><input type="checkbox" checked={perpetual} onChange={e => setPerpetual(e.target.checked)} />Agency evidence states there is no expiration.</label>
    </>}
    {target && <>
      <label className="block text-sm font-medium">Decision / scope notes<textarea className={input} rows={3} maxLength={2000} minLength={10}
        required={['ready_for_review','signed_off','draft','rejected','void'].includes(target)} value={note} onChange={e => setNote(e.target.value)} /></label>
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
      <button className={primary} disabled={busy} type="submit">{busy ? 'Saving…' : action[target]}</button>
    </>}
  </form>;
}

export function MarketAccessPanel({ onProducts, onCheck }: { onProducts: () => void; onCheck: () => void }) {
  const { role } = useAuth();
  const approver = role === 'owner' || role === 'manager';
  const [options, setOptions] = useState<MarketOptions | null>(null);
  const [records, setRecords] = useState<MarketApplication[] | null>(null);
  const [catalog, setCatalog] = useState<CatalogReadiness | null>(null);
  const [catalogError, setCatalogError] = useState('');
  const [error, setError] = useState('');
  const [creating, setCreating] = useState(false);
  const [busy, setBusy] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const [filter, setFilter] = useState('');
  const [home, setHome] = useState('');
  const [destination, setDestination] = useState('');
  const [program, setProgram] = useState('out_of_state_supplier');
  const [category, setCategory] = useState('');
  const [activity, setActivity] = useState('');
  const [history, setHistory] = useState<RecallEvent[] | null>(null);
  const [historyError, setHistoryError] = useState('');
  const [showCatalog, setShowCatalog] = useState(false);
  const requestId = useRef<string | null>(null);
  const requestScope = useRef('');
  const reload = () => {
    setError(''); setRecords(null);
    Promise.all([api.marketOptions(), api.marketApplications()]).then(([o,r]) => {
      if (!Array.isArray(r.applications) || !Array.isArray(o.states)) throw new Error('Invalid application response');
      setOptions(o); setRecords(r.applications);
    }).catch(err => setError(errorMessage(err)));
  };
  const reloadCatalog = () => {
    setCatalog(null); setCatalogError('');
    api.marketCatalog().then(r => {
      if (!Array.isArray(r.products)) throw new Error('Invalid catalog response');
      setCatalog(r);
    }).catch(err => setCatalogError(errorMessage(err)));
  };
  useEffect(() => { reload(); reloadCatalog(); }, []);
  const record = records?.find(r => r.id === selected);
  useEffect(() => {
    setHistory(null); setHistoryError('');
    if (!record) return;
    let live = true;
    api.marketHistory(record.id).then(r => { if (live) setHistory(r.events); })
      .catch(err => { if (live) setHistoryError(errorMessage(err)); });
    return () => { live = false; };
  }, [record?.id, record?.status]);
  const add = async (event: FormEvent) => {
    event.preventDefault(); if (busy) return; setBusy(true); setError('');
    const scope = JSON.stringify([home,destination,program,category,activity]);
    if (!requestId.current || requestScope.current !== scope) { requestId.current = crypto.randomUUID(); requestScope.current = scope; }
    try {
      const next = await api.marketCreate({ request_id: requestId.current, home_state: home, destination_state: destination,
        program, category, activity });
      setRecords(old => [next, ...(old || []).filter(r => r.id !== next.id)]);
      setSelected(next.id); setCreating(false); requestId.current = null; setActivity('');
    } catch (err) { setError(errorMessage(err)); }
    finally { setBusy(false); }
  };
  const visible = records?.filter(r => [r.destination_state,r.home_state,r.program,r.category,r.activity,labels[r.status]].join(' ').toLowerCase().includes(filter.toLowerCase())) || [];
  return <section className="space-y-5 p-4 sm:p-6">
    <header className="flex flex-wrap items-start justify-between gap-3">
      <div><h2 className="text-xl font-bold text-slate-900">Market access</h2>
        <p className="mt-1 text-sm text-slate-600">Prepare out-of-state vendor, supplier and other interstate permit applications.</p></div>
      <button type="button" className={primary} disabled={!options || records === null} onClick={() => setCreating(v => !v)}><Plus size={16} /> New application</button>
    </header>
    <div className="grid gap-3 sm:grid-cols-3">
      <div className="rounded-xl border border-slate-200 p-4"><p className="text-sm text-slate-600">Applications in progress</p><p className="mt-1 text-2xl font-bold">{records ? records.filter(r => !['accepted','void','rejected'].includes(r.status)).length : '—'}</p></div>
      <div className="rounded-xl border border-slate-200 p-4"><p className="text-sm text-slate-600">Expiry or renewal attention</p><p className="mt-1 text-2xl font-bold">{records ? records.filter(r => r.renewal && r.renewal.level !== 'recorded').length : '—'}</p></div>
      <div className="rounded-xl border border-slate-200 p-4"><p className="text-sm text-slate-600">QuickBooks SKU matches</p><p className="mt-1 text-2xl font-bold">{catalog ? catalog.matched + ' / ' + catalog.count : '—'}</p></div>
    </div>
    <p className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900"><ShieldCheck className="mr-1 inline" size={16} /> Recorded applications and catalog matches are not authorization to sell or ship. Verify the applicable licenses, registrations and rules.</p>
    {error && <div role="alert" className="flex flex-wrap items-center gap-2 rounded-lg bg-red-50 p-3 text-sm text-red-800">{error}<button className={secondary} onClick={reload}>Reload applications</button></div>}
    {creating && options && <form onSubmit={add} className="space-y-4 rounded-xl border border-blue-200 p-4">
      <h3 className="font-semibold">Application scope</h3>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="text-sm font-medium">Home state<select className={input} required value={home} onChange={e => setHome(e.target.value)}><option value="">Choose state</option>{options.states.map(s => <option key={s}>{s}</option>)}</select></label>
        <label className="text-sm font-medium">Destination state<select className={input} required value={destination} onChange={e => setDestination(e.target.value)}><option value="">Choose state</option>{options.states.filter(s => s !== home).map(s => <option key={s}>{s}</option>)}</select></label>
        <label className="text-sm font-medium">Program (to confirm)<select className={input} required value={program} onChange={e => setProgram(e.target.value)}>{options.programs.map(s => <option key={s} value={s}>{readable(s)}</option>)}</select></label>
        <label className="text-sm font-medium">Product category<select className={input} required value={category} onChange={e => setCategory(e.target.value)}><option value="">Choose category</option>{options.categories.map(s => <option key={s} value={s}>{readable(s)}</option>)}</select></label>
      </div>
      <label className="block text-sm font-medium">Intended activity and receiving party<textarea className={input} rows={3} required minLength={5} maxLength={1000} placeholder="e.g., supply licensed wholesalers in the destination state" value={activity} onChange={e => setActivity(e.target.value)} /></label>
      {destination && safeLink(options.agency_directory) && <a href={options.agency_directory} className="block text-sm font-medium text-blue-700 underline" target="_blank" rel="noreferrer">TTB directory of state and local alcohol authorities</a>}
      {destination && (safeLink(options.research_sources[destination]) ? <a className="text-sm font-semibold text-blue-700 underline" href={safeLink(options.research_sources[destination])} target="_blank" rel="noreferrer">Official agency research starting point</a> : <p className="text-sm text-amber-800">No agency starting link curated for this state. Confirm the agency and exact program before review.</p>)}
      <div className="flex gap-2"><button type="submit" className={primary} disabled={busy || home === destination}>{busy ? 'Saving…' : 'Create draft'}</button>
        <button type="button" className={secondary} disabled={busy} onClick={() => setCreating(false)}>Cancel</button></div>
    </form>}
    <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
      <div className="rounded-xl border border-slate-200 p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2"><h3 className="font-semibold">Applications</h3><label className="flex items-center gap-1 text-sm"><Search size={14} /><input aria-label="Search applications" className={input} placeholder="Search state or program" value={filter} onChange={e => setFilter(e.target.value)} /></label></div>
        {records === null ? <p role="status" className="text-sm">{error ? 'Application data unavailable' : 'Loading applications…'}</p>
          : !visible.length ? <p className="py-6 text-sm text-slate-500">{records.length ? 'No matching applications.' : 'No applications recorded. Create your first application to begin.'}</p>
          : <ul className="space-y-2">{visible.map(r => <li key={r.id}>
            <button className={'w-full rounded-lg border px-3 py-3 text-left ' + (selected === r.id ? 'border-blue-500 bg-blue-50' : 'border-slate-200 hover:bg-slate-50')} onClick={() => setSelected(r.id)} aria-pressed={selected === r.id}>
              <span className="flex flex-wrap items-center gap-2 font-semibold">{r.home_state}<ArrowRight size={14} />{r.destination_state}<span className="ml-auto text-xs font-medium text-slate-700">{labels[r.status]}</span></span>
              <span className="mt-1 block text-sm text-slate-600 capitalize">{readable(r.program)} · {readable(r.category)}</span>
              {r.renewal && r.renewal.level !== 'recorded' && <span className="text-xs font-semibold text-red-700">{r.renewal.days_left < 0 ? 'Recorded authorization expired' : 'Renewal attention · ' + r.renewal.days_left + ' days'}</span>}
            </button>
          </li>)}</ul>}
      </div>
      <div className="rounded-xl border border-slate-200 p-4 space-y-3">
        {record && options ? <>
          <div><h3 className="text-lg font-semibold">{record.home_state} → {record.destination_state}</h3><p className="text-sm capitalize text-slate-600">{readable(record.program)} · {readable(record.category)}</p></div>
          <p className="text-sm">{record.activity}</p><p className="text-sm font-medium">{labels[record.status]}</p>
          <button type="button" className={secondary + " inline-flex items-center gap-2"} onClick={() => downloadBrief(record, options)}><Download size={15} /> Download preparation brief</button>
          {safeLink(options.research_sources[record.destination_state] || options.agency_directory) && <a href={options.research_sources[record.destination_state] || options.agency_directory} target="_blank" rel="noreferrer" className="block text-sm font-medium text-blue-700 underline">Find official agency application instructions</a>}
          {record.filing_route && <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-sm space-y-2">
            <h4 className="font-semibold">{record.filing_route.agency} · {readable(record.filing_route.mode)}</h4>
            <ol className="list-decimal pl-5 space-y-1">{record.filing_route.steps.map(step => <li key={step}>{step}</li>)}</ol>
            {safeLink(record.filing_route.url) && <a className="text-blue-700 font-semibold underline" href={record.filing_route.url} target="_blank" rel="noreferrer">Open official application</a>}
            {safeLink(record.filing_route.instructions) && <a className="block text-blue-700 underline" href={record.filing_route.instructions} target="_blank" rel="noreferrer">Agency filing instructions</a>}
            <p className="text-xs text-slate-600">Lion BI does not transmit a government filing. Record a real receipt after submission.</p>
          </div>}
          {record.source_url && safeLink(record.source_url) && <a href={record.source_url} target="_blank" rel="noreferrer" className="text-sm text-blue-700 underline">Reviewed agency guidance</a>}
          {record.review_note && <p className="text-sm text-slate-600">{record.review_note}</p>}
          {record.submitted_reference && <p className="text-sm">Submission reference: {record.submitted_reference}</p>}
          {record.authorization_number && <p className="text-sm">Authorization: {record.authorization_number} · {record.expires_on ? 'Expires ' + record.expires_on : 'No expiry attested'}</p>}
          {safeLink(record.certificate_url) && <a href={record.certificate_url} target="_blank" rel="noreferrer" className="text-sm text-blue-700 underline">Authorization evidence</a>}
          <DecisionForm key={record.id + record.status} record={record} options={options} approver={approver} onSaved={next => setRecords(old => (old || []).map(r => r.id === next.id ? next : r))} />
          <details className="border-t border-slate-200 pt-3"><summary className="cursor-pointer text-sm font-semibold">Audit history</summary>
            {historyError ? <p role="alert" className="text-sm text-red-700">{historyError}</p> : history === null ? <p className="text-sm">Loading history…</p> : <ul className="mt-2 space-y-2">{history.map((e,i) => <li key={e.created_at + i} className="text-xs text-slate-600"><span className="font-semibold">{e.to_status ? labels[e.to_status as MarketStatus] || e.to_status : readable(e.event_type)}</span> · {e.created_at}<p>{e.note}</p></li>)}</ul>}
          </details>
        </> : <div className="py-12 text-center text-sm text-slate-500"><FileCheck className="mx-auto mb-2" size={25} />Select an application to review evidence, actions and history.</div>}
      </div>
    </div>
    {options && <ControlReview options={options} />}
    <div className="rounded-xl border border-slate-200 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2"><div><h3 className="font-semibold">Catalog reconciliation</h3><p className="text-sm text-slate-600">Identify active QuickBooks products without an unambiguous registry SKU.</p></div>
        <button className={secondary} onClick={() => setShowCatalog(v => !v)}>{showCatalog ? 'Hide products' : 'Review products'}</button></div>
      {catalogError && <div className="mt-3 text-sm text-red-700" role="alert">{catalogError} <button className={secondary} onClick={reloadCatalog}>Retry</button></div>}
      {showCatalog && catalog && <div className="mt-3 max-h-72 overflow-auto"><table className="w-full text-left text-sm"><thead><tr><th className="p-2">Product</th><th className="p-2">SKU</th><th className="p-2">Registry match</th></tr></thead>
        <tbody>{catalog.products.map(p => <tr key={p.item_id} className="border-t"><td className="p-2">{p.name}</td><td className="p-2">{p.sku || 'Missing'}</td><td className="p-2 capitalize">{readable(p.status)}</td></tr>)}</tbody></table></div>}
      <div className="mt-3 flex flex-wrap gap-2"><button className={secondary} onClick={onProducts}>Set up compliance registry</button><button className={secondary} onClick={onCheck}>Check shipment</button></div>
    </div>
  </section>;
}


function ControlReview({ options }: { options: MarketOptions }) {
  const [state, setState] = useState('NY');
  const [category, setCategory] = useState('spirits');
  const [data, setData] = useState<Awaited<ReturnType<typeof api.coverage>> | null>(null);
  const [attention, setAttention] = useState<Awaited<ReturnType<typeof api.attention>> | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const review = async () => {
    setBusy(true); setError(''); setData(null); setAttention(null);
    try {
      const [coverage, work] = await Promise.all([api.coverage(state, category), api.attention()]);
      setData(coverage); setAttention(work);
    } catch (e) { setError(errorMessage(e)); } finally { setBusy(false); }
  };
  return <div className="rounded-xl border border-slate-200 p-4 space-y-3">
    <h3 className="font-semibold">Regulatory evidence & Lola attention</h3>
    <p className="text-sm text-slate-600">Check the current rulebook for this state and category. Missing evidence is not clearance.</p>
    <div className="flex flex-wrap gap-2 items-end">
      <label className="text-sm">State<select className={input} value={state} disabled={busy} onChange={e=>{setState(e.target.value);setData(null);}}>{options.states.map(x=><option key={x}>{x}</option>)}</select></label>
      <label className="text-sm">Category<select className={input} value={category} disabled={busy} onChange={e=>{setCategory(e.target.value);setData(null);}}>{options.categories.map(x=><option key={x} value={x}>{readable(x)}</option>)}</select></label>
      <button type="button" className={secondary} disabled={busy} onClick={()=>void review()}>{busy?'Checking…':'Review evidence'}</button>
    </div>
    {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
    {data && <ul className="divide-y divide-slate-200">{data.topics.map(t=><li key={t.topic} className="py-2 flex flex-wrap items-center gap-2 text-sm"><span className="flex-1 capitalize">{readable(t.topic.replaceAll('.', ' · '))}</span><span className={t.status==='verified'?'text-emerald-700':'text-amber-700'}>{t.status==='verified'?'Verified evidence':t.status==='missing'?'Missing evidence':'Needs review'}</span>{safeLink(t.source_url) && <a className="text-blue-700 underline" href={t.source_url} target="_blank" rel="noreferrer">Source</a>}{t.last_checked_at && <small>{t.last_checked_at.slice(0,10)}</small>}</li>)}</ul>}
    {attention && <div><h4 className="font-medium text-sm">Company attention ({attention.items.length})</h4>{attention.items.length===0?<p className="text-sm text-slate-600">No attention items from recorded evidence.</p>:<ul className="space-y-2 mt-2">{attention.items.map(a=><li key={a.key} className="text-sm"><strong className={a.urgent?'text-red-700':'text-slate-800'}>{a.title}</strong><p>{a.detail}</p></li>)}</ul>}</div>}
  </div>;
}
