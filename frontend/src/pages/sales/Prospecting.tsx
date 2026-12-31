import { useState } from 'react';
import { MapPin, Target, TrendingUp } from 'lucide-react';
import { api } from '../../lib/api';
import { tl, useT } from '../../lib/i18n';
import { Button, field, Pill, Section } from './fieldUi';

type Prospect = { state: string; permit: string; name: string; street: string; city: string; zip: string;
  category: string; license_type: string; expiry: string; miles: number; source_date: string | null };
type Source = { status: 'available' | 'limited' | 'unavailable'; as_of: string | null; note: string };
type Result = { sources: Record<string, Source>; items: Prospect[]; reason: string | null; matching_warning?: string | null };
type Opportunity = { item_id: string; name: string; sku: string; signal: string; reason: string };
type Opportunities = { items: Opportunity[]; reason: string | null };

/** Fixed sentences the server writes in English. Anything not listed is shown as it came. */
const SERVER: Record<string, string> = {
  available: 'disponible', limited: 'limitado', unavailable: 'no disponible',
  'Package retail': 'Licorería o vinos', 'Grocery retail': 'Bodega o supermercado', 'On-premise': 'Consumo en el lugar',
  'Official active-license feed; confirm status before visit.': 'Lista oficial de licencias activas; confirme el estado antes de visitar.',
  'NY license feed unavailable': 'La lista de licencias de NY no está disponible',
  'Official monthly report; geocoded subset, verify active status before visit.': 'Informe mensual oficial, parcial; confirme el estado antes de visitar.',
  'No verified NJ monthly registry imported': 'Todavía no se ha cargado el registro mensual de NJ',
  'NJ monthly registry is stale; refresh required': 'El registro mensual de NJ está desactualizado', 'NJ registry unavailable': 'El registro de NJ no está disponible',
  'Some current or historical customer records lack complete delivery addresses; confirm duplicate status.': 'A algunos clientes les falta la dirección completa; confirme que no estén repetidos.',
  'Company customer matching is incomplete; no prospects shown.': 'No se pudo comparar con todos sus clientes; no se muestran prospectos.',
  'No unmatched licensed prospects in the available source coverage.': 'No se encontraron negocios nuevos con licencia en esta zona.',
  'Account address unavailable.': 'La dirección del cliente no está disponible.', 'Verified state, ZIP and linked license are required.': 'Se necesita estado, código postal y licencia vinculada.',
  'License cohort cannot be verified.': 'No se pudieron verificar las licencias para comparar.', 'Current NJ registry required to compare licenses.': 'Se necesita el registro actual de NJ para comparar licencias.',
  'Current license evidence unavailable.': 'No se pudieron leer las licencias actuales.', 'Target license could not be verified for this ZIP.': 'No se pudo verificar la licencia de este cliente en este código postal.',
  'Not enough comparable licensed accounts in this ZIP.': 'No hay suficientes clientes parecidos en este código postal.', 'Target invoice history is incomplete.': 'El historial de facturas de este cliente está incompleto.',
  'Not enough comparable, observed accounts for private recommendations.': 'No hay suficientes clientes parecidos para recomendar sin revelar datos de otros.', 'No qualifying placement gaps found.': 'No se encontraron oportunidades claras.',
  'Strong local adoption': 'Muy vendido en la zona', 'Local adoption': 'Se vende en la zona',
  'Purchased by comparable accounts in the last 90 days; no purchase observed here in the last 365 days.': 'Lo compraron clientes parecidos en los últimos 90 días; aquí no se ha comprado en 365 días.',
};
const server = (text: string) => tl(text, SERVER[text] ?? text);

function errorText(e: unknown) { return e instanceof Error ? e.message : tl('Request failed. Please retry.', 'No se pudo completar. Intente de nuevo.'); }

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
      await api.post('/api/workspace/tasks', { title: title.slice(0, 200), details: (details + (notes ? tl('\nRep notes: ', '\nNotas del vendedor: ') + notes : '')).slice(0, 4000),
        priority: 'normal', due_at: new Date(due + 'T16:00:00').toISOString() });
      setSaved(true);
    } catch (e) { setError(errorText(e)); }
    finally { setSaving(false); }
  }
  return <div className="mt-3 space-y-2">
    {saved ? <p role="status" className="text-emerald-800">{tl('Action plan saved to My Tasks.', 'Plan de acción guardado en Mis tareas.')}</p> :
      <><Button onClick={() => expand(!expanded)} aria-expanded={expanded}><Target size={16} aria-hidden="true" />{expanded ? tl('Close plan', 'Cerrar plan') : tl('Create action plan', 'Crear plan de acción')}</Button>
        {expanded && <div className="space-y-3 rounded-lg bg-slate-50 p-3">
          <p className="whitespace-pre-line text-sm text-slate-700">{details}</p>
          <label className="block text-xs font-semibold">{tl('Follow-up date', 'Fecha de seguimiento')}<input type="date" aria-label={tl('Follow-up date', 'Fecha de seguimiento')} className={field + ' mt-1 block w-full'} value={due} onChange={e => setDue(e.target.value)} /></label>
          <label className="block text-xs font-semibold">{tl('Visit notes', 'Notas de la visita')}<textarea maxLength={1000} className={field + ' mt-1 block w-full'} value={notes} onChange={e => setNotes(e.target.value)} /></label>
          <Button kind="primary" disabled={!due || saving} onClick={() => void save()}>{saving ? tl('Saving…', 'Guardando…') : tl('Save to My Tasks', 'Guardar en Mis tareas')}</Button>
        </div>}</>}
    {error && <p role="alert" className="text-red-700">{error}</p>}
  </div>;
}

export function Prospecting() {
  useT();
  const [radius, setRadius] = useState('2');
  const [result, setResult] = useState<Result>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  function search() {
    setError(''); setResult(undefined);
    if (!navigator.geolocation) { setError(tl('Location is unavailable on this device.', 'La ubicación no está disponible en este dispositivo.')); return; }
    setBusy(true);
    navigator.geolocation.getCurrentPosition(p => {
      const lat = p.coords.latitude.toFixed(3), lon = p.coords.longitude.toFixed(3);
      api.get<Result>('/api/field/prospects?lat=' + lat + '&lon=' + lon + '&radius=' + radius)
        .then(setResult).catch(e => setError(errorText(e))).finally(() => setBusy(false));
    }, () => { setError(tl('Allow location access to look for nearby businesses.', 'Permita el acceso a su ubicación para buscar negocios cercanos.')); setBusy(false); },
    { enableHighAccuracy: false, timeout: 12000, maximumAge: 60000 });
  }
  return <div className="space-y-4">
    <Section title={tl('New business near you', 'Negocios nuevos cerca de usted')} note={tl('Find potential accounts in the NY and NJ public licensing registries. Your approximate location is shared with NY Open Data only when you search.', 'Encuentre posibles clientes en los registros públicos de licencias de NY y NJ. Su ubicación aproximada se comparte con NY Open Data solo cuando busca.')}>
      <div className="flex flex-wrap items-end gap-3">
        <label className="text-xs font-semibold">{tl('Search radius', 'Distancia')}<select className={field + ' mt-1 block'} value={radius} disabled={busy} onChange={e => { setRadius(e.target.value); setResult(undefined); }}>
          {[1, 2, 3, 5].map(n => <option key={n} value={n}>{n} mi</option>)}
        </select></label>
        <Button kind="primary" onClick={search} disabled={busy}><MapPin size={16} aria-hidden="true" />{busy ? tl('Searching…', 'Buscando…') : tl('Find prospects near me', 'Buscar prospectos cerca')}</Button>
      </div>
      {error && <p role="alert" className="mt-3 text-red-700">{error}</p>}
      {result && <div className="mt-4 space-y-2 border-t border-slate-100 pt-3">
        {Object.entries(result.sources).map(([s, source]) => <div className="flex flex-wrap items-center gap-2 text-xs" key={s}>
          <Pill tone={source.status === 'available' ? 'good' : 'warn'}>{s} · {server(source.status)}</Pill>
          <span>{source.as_of && source.as_of + ' · '}{server(source.note)}</span>
        </div>)}
      </div>}
    </Section>
    {result && <Section title={tl('Suggested prospects', 'Prospectos sugeridos')} note={tl('Nearest first, straight-line mileage. Unmatched does not prove a business is a new account. Confirm ownership and license before selling.', 'Primero los más cercanos, en línea recta. Que no coincida no prueba que sea un cliente nuevo. Confirme el dueño y la licencia antes de vender.')}>
      {result.matching_warning && <p className="mb-2 text-amber-900">{server(result.matching_warning)}</p>}
      {result.reason && <p className="text-slate-600">{server(result.reason)}</p>}
      <ul className="divide-y divide-slate-100">
        {result.items.map(p => <li key={p.state + p.permit} className="py-4">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div><p className="font-semibold text-slate-900">{p.name}</p><p className="text-xs text-slate-600">{p.street}, {p.city}, {p.state} {p.zip}</p></div>
            <Pill tone="info">{p.miles} mi</Pill>
          </div>
          <div className="mt-2 flex flex-wrap gap-2"><Pill>{server(p.category)}</Pill><Pill>{p.state} {p.permit}</Pill><Pill>{tl('Listed expiry', 'Vence')} {p.expiry}</Pill></div>
          <Plan title={tl('Prospect: ', 'Prospecto: ') + p.name} details={p.street + ', ' + p.city + ', ' + p.state + ' ' + p.zip + tl('\nLicense ', '\nLicencia ') + p.permit + ' (' + p.license_type + ').' + tl('\n1. Confirm current active license, purchasing privileges and no existing customer record.\n2. Visit and identify the buyer, current selection and needs.\n3. Present eligible products and approved prices; ask for a trial placement.\n4. Record the outcome and schedule the next follow-up.', '\n1. Confirme que la licencia está activa, qué puede comprar y que no sea ya un cliente.\n2. Visite e identifique al comprador, lo que vende hoy y lo que necesita.\n3. Presente productos permitidos y precios aprobados; pida una primera colocación.\n4. Anote el resultado y programe el próximo seguimiento.')}/>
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
  return <Section title={tl('Product placement opportunities', 'Oportunidades de colocación')} note={tl('Based on anonymous invoice activity across comparable licensed stores in this ZIP, not shelf inventory.', 'Según facturas anónimas de tiendas con licencia parecida en este código postal, no según el inventario del estante.')}>
    <Button onClick={() => void search()} disabled={busy}><TrendingUp size={16} aria-hidden="true" />{busy ? tl('Analyzing…', 'Analizando…') : tl('Find product opportunities', 'Buscar oportunidades')}</Button>
    {error && <p role="alert" className="mt-3 text-red-700">{error}</p>}
    {result?.reason && <p className="mt-3 text-slate-600">{server(result.reason)}</p>}
    {result && <ul className="mt-2 divide-y divide-slate-100">
      {result.items.map(item => <li key={item.item_id} className="py-3">
        <div className="flex flex-wrap items-center justify-between gap-2"><strong>{item.name}</strong><Pill tone="good">{server(item.signal)}</Pill></div>
        <p className="text-xs text-slate-600">{item.sku && 'SKU ' + item.sku + ' · '}{server(item.reason)}</p>
        <Plan title={tl('Placement: ', 'Colocación: ') + item.name + tl(' at ', ' en ') + accountName} details={tl(`1. Check license privileges, actual stock and approved price.\n2. Ask buyer about assortment gap for ${item.name}.\n3. Present sell sheet and propose trial quantity if eligible.\n4. Record placement or objection; check shelf movement on next visit.`, `1. Revise lo que permite la licencia, la existencia real y el precio aprobado.\n2. Pregunte al comprador por qué no tiene ${item.name}.\n3. Muestre la hoja de venta y proponga una cantidad de prueba si puede venderlo.\n4. Anote la colocación o la objeción; revise el movimiento en la próxima visita.`)} />
      </li>)}
    </ul>}
  </Section>;
}
