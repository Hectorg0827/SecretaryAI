import { useState } from 'react';
import { MapPin, Target, TrendingUp } from 'lucide-react';
import { api } from '../../lib/api';
import { Button, field, Pill, Section } from './fieldUi';

type Prospect = { state: string; permit: string; name: string; street: string; city: string; zip: string;
  category: string; license_type: string; expiry: string; miles: number; source_date: string | null };
type Source = { status: 'available' | 'limited' | 'unavailable'; as_of: string | null; note: string };
type Result = { sources: Record<string, Source>; items: Prospect[]; reason: string | null; matching_warning?: string | null };
type Opportunity = { item_id: string; name: string; sku: string; signal: string; reason: string };
type Opportunities = { items: Opportunity[]; reason: string | null };

function errorText(e: unknown) { return e instanceof Error ? e.message : 'Request failed. Please retry.'; }

function Plan({ title, details }: { title: string; details: string }) {
  const [expanded, expand] = useState(false);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState('');
  const [due, setDue] = useState('');
  const [notes, setNotes] = useState('');
  async function save() {
    if (saving || saved || !due) return;
    setSaving(true); setError('');
    try {
      await api.post('/api/workspace/tasks', { title: title.slice(0, 200), details: (details + (notes ? '\nRep notes: ' + notes : '')).slice(0, 4000),
        priority: 'normal', due_at: new Date(due + 'T16:00:00').toISOString() });
      setSaved(true);
    } catch (e) { setError(errorText(e)); }
    finally { setSaving(false); }
  }
  return <div className="mt-3 space-y-2">
    {saved ? <p role="status" className="text-emerald-800">Action plan saved to My Tasks.</p> :
      <><Button onClick={() => expand(!expanded)} aria-expanded={expanded}><Target size={16} aria-hidden="true" />{expanded ? 'Close plan' : 'Create action plan'}</Button>
        {expanded && <div className="space-y-3 rounded-lg bg-slate-50 p-3">
          <p className="whitespace-pre-line text-sm text-slate-700">{details}</p>
          <label className="block text-xs font-semibold">Follow-up date<input type="date" aria-label="Follow-up date" className={field + ' mt-1 block w-full'} value={due} onChange={e => setDue(e.target.value)} /></label>
          <label className="block text-xs font-semibold">Visit notes<textarea maxLength={1000} className={field + ' mt-1 block w-full'} value={notes} onChange={e => setNotes(e.target.value)} /></label>
          <Button kind="primary" disabled={!due || saving} onClick={() => void save()}>{saving ? 'Saving…' : 'Save to My Tasks'}</Button>
        </div>}</>}
    {error && <p role="alert" className="text-red-700">{error}</p>}
  </div>;
}

export function Prospecting() {
  const [radius, setRadius] = useState('2');
  const [result, setResult] = useState<Result>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  function search() {
    setError(''); setResult(undefined);
    if (!navigator.geolocation) { setError('Location is unavailable on this device.'); return; }
    setBusy(true);
    navigator.geolocation.getCurrentPosition(p => {
      const lat = p.coords.latitude.toFixed(3), lon = p.coords.longitude.toFixed(3);
      api.get<Result>('/api/field/prospects?lat=' + lat + '&lon=' + lon + '&radius=' + radius)
        .then(setResult).catch(e => setError(errorText(e))).finally(() => setBusy(false));
    }, () => { setError('Allow location access to look for nearby businesses.'); setBusy(false); },
    { enableHighAccuracy: false, timeout: 12000, maximumAge: 60000 });
  }
  return <div className="space-y-4">
    <Section title="New business near you" note="Find potential accounts in the NY and NJ public licensing registries. Your approximate location is shared with NY Open Data only when you search.">
      <div className="flex flex-wrap items-end gap-3">
        <label className="text-xs font-semibold">Search radius<select className={field + ' mt-1 block'} value={radius} disabled={busy} onChange={e => { setRadius(e.target.value); setResult(undefined); }}>
          {[1, 2, 3, 5].map(n => <option key={n} value={n}>{n} mi</option>)}
        </select></label>
        <Button kind="primary" onClick={search} disabled={busy}><MapPin size={16} aria-hidden="true" />{busy ? 'Searching…' : 'Find prospects near me'}</Button>
      </div>
      {error && <p role="alert" className="mt-3 text-red-700">{error}</p>}
      {result && <div className="mt-4 space-y-2 border-t border-slate-100 pt-3">
        {Object.entries(result.sources).map(([s, source]) => <div className="flex flex-wrap items-center gap-2 text-xs" key={s}>
          <Pill tone={source.status === 'available' ? 'good' : 'warn'}>{s} · {source.status}</Pill>
          <span>{source.as_of && source.as_of + ' · '}{source.note}</span>
        </div>)}
      </div>}
    </Section>
    {result && <Section title="Suggested prospects" note="Nearest first, straight-line mileage. Unmatched does not prove a business is a new account. Confirm ownership and license before selling.">
      {result.matching_warning && <p className="mb-2 text-amber-900">{result.matching_warning}</p>}
      {result.reason && <p className="text-slate-600">{result.reason}</p>}
      <ul className="divide-y divide-slate-100">
        {result.items.map(p => <li key={p.state + p.permit} className="py-4">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div><p className="font-semibold text-slate-900">{p.name}</p><p className="text-xs text-slate-600">{p.street}, {p.city}, {p.state} {p.zip}</p></div>
            <Pill tone="info">{p.miles} mi</Pill>
          </div>
          <div className="mt-2 flex flex-wrap gap-2"><Pill>{p.category}</Pill><Pill>{p.state} {p.permit}</Pill><Pill>Listed expiry {p.expiry}</Pill></div>
          <Plan title={'Prospect: ' + p.name} details={p.street + ', ' + p.city + ', ' + p.state + ' ' + p.zip + '\nLicense ' + p.permit + ' (' + p.license_type + ').\n1. Confirm current active license, purchasing privileges and no existing customer record.\n2. Visit and identify the buyer, current selection and needs.\n3. Present eligible products and approved prices; ask for a trial placement.\n4. Record the outcome and schedule the next follow-up.'}/>
        </li>)}
      </ul>
    </Section>}
  </div>;
}

export function PlacementOpportunities({ accountId, accountName }: { accountId: string; accountName: string }) {
  const [result, setResult] = useState<Opportunities>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function search() {
    setBusy(true); setError(''); setResult(undefined);
    try { setResult(await api.get<Opportunities>(`/api/field/opportunities/${encodeURIComponent(accountId)}`)); }
    catch (e) { setError(errorText(e)); }
    finally { setBusy(false); }
  }
  return <Section title="Product placement opportunities" note="Based on anonymous invoice activity across comparable licensed stores in this ZIP, not shelf inventory.">
    <Button onClick={() => void search()} disabled={busy}><TrendingUp size={16} aria-hidden="true" />{busy ? 'Analyzing…' : 'Find product opportunities'}</Button>
    {error && <p role="alert" className="mt-3 text-red-700">{error}</p>}
    {result?.reason && <p className="mt-3 text-slate-600">{result.reason}</p>}
    {result && <ul className="mt-2 divide-y divide-slate-100">
      {result.items.map(item => <li key={item.item_id} className="py-3">
        <div className="flex flex-wrap items-center justify-between gap-2"><strong>{item.name}</strong><Pill tone="good">{item.signal}</Pill></div>
        <p className="text-xs text-slate-600">{item.sku && 'SKU ' + item.sku + ' · '}{item.reason}</p>
        <Plan title={'Placement: ' + item.name + ' at ' + accountName} details={'1. Check license privileges, actual stock and approved price.\n2. Ask buyer about assortment gap for ' + item.name + '.\n3. Present sell sheet and propose trial quantity if eligible.\n4. Record placement or objection; check shelf movement on next visit.'} />
      </li>)}
    </ul>}
  </Section>;
}
