import { useCallback, useEffect, useState } from 'react';
import { complianceDepartmentApi as dept, type JourneyItem } from '../../lib/complianceDepartmentApi';
import { tl } from '../../lib/i18n';
import { errorText, INPUT, PRIMARY, SECONDARY } from './shared';

const NEXT: Record<string, string[]> = {
  not_started: ['in_progress', 'not_applicable'], in_progress: ['submitted', 'waived', 'not_applicable'],
  submitted: ['approved', 'rejected'], approved: ['in_progress', 'expired'], rejected: ['in_progress'], expired: ['in_progress'],
  waived: ['in_progress'], not_applicable: ['not_started'],
};
const TYPES = ['ttb_importer_permit', 'state_wholesaler_license', 'fda_facility_registration', 'fda_prior_notice', 'fsvp_program', 'formula_approval',
  'lab_analysis', 'hemp_coa', 'cola_application', 'cola_waiver', 'label_checklist', 'fda_food_label', 'organic_certificate',
  'organic_import_certificate', 'organic_label_review', 'state_brand_registration'];

function statusLabel(status: string): string {
  return ({
    not_started: tl('Not started', 'Sin empezar'), in_progress: tl('Working on it', 'En proceso'), submitted: tl('Submitted', 'Enviado'),
    approved: tl('Approved', 'Aprobado'), rejected: tl('Rejected', 'Rechazado'), expired: tl('Expired', 'Vencido'),
    waived: tl('Waived', 'Exento'), not_applicable: tl('Not needed', 'No hace falta'),
  } as Record<string, string>)[status] ?? status;
}

const typeLabel = (type: string) => type.replace(/_/g, ' ').replace(/\b(ttb|fda|cola|fsvp|coa)\b/g, (w) => w.toUpperCase());

function Item({ item, canEdit, onSaved }: { item: JourneyItem; canEdit: boolean; onSaved: () => void }) {
  const [open, setOpen] = useState(false);
  const [status, setStatus] = useState(item.status);
  const [expires, setExpires] = useState(item.expires_on?.slice(0, 10) ?? '');
  const [reference, setReference] = useState(item.reference_number ?? '');
  const [checklist, setChecklist] = useState(item.checklist ?? []);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const save = async () => {
    setBusy(true);
    setError('');
    try {
      await dept.journeyStatus(item.id, {
        status, checklist, reference_number: reference.trim(), ...(expires ? { expires_on: expires } : {}) });
      setOpen(false);
      onSaved();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  const done = checklist.filter((c) => c.done).length;
  return (
    <li className="py-3 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <p className="font-medium text-slate-900">{item.title}</p>
          <p className="text-slate-600">
            {statusLabel(item.status)}{checklist.length > 0 && ` · ${done}/${checklist.length}`}
            {item.expires_on && ` · ${tl('expires', 'vence')} ${item.expires_on.slice(0, 10)}`}
            {item.reminder && <span className="ml-1 font-medium text-amber-800">
              {item.reminder.level === 'expired' ? tl('Expired', 'Vencido') : `${tl('Renew now', 'Renovar ya')}: ${item.reminder.days_left} ${tl('days left', 'días')}`}</span>}
          </p>
        </div>
        {canEdit && <button type="button" className={SECONDARY} aria-expanded={open} onClick={() => setOpen(!open)}>{open ? tl('Close', 'Cerrar') : tl('Update', 'Actualizar')}</button>}
      </div>
      {open && (
        <div className="mt-2 space-y-3 rounded-xl bg-slate-50 p-3">
          {checklist.map((c, i) => (
            <label key={c.label} className="flex items-center gap-2"><input type="checkbox" checked={c.done}
              onChange={(e) => setChecklist(checklist.map((x, j) => (i === j ? { ...x, done: e.target.checked } : x)))} />{c.label}</label>
          ))}
          <div className="grid gap-3 sm:grid-cols-3">
            <label className="text-xs font-medium text-slate-700">{tl('Status', 'Estado')}
              <select className={INPUT} value={status} onChange={(e) => setStatus(e.target.value)}>
                {[item.status, ...(NEXT[item.status] ?? [])].map((s) => <option key={s} value={s}>{statusLabel(s)}</option>)}
              </select></label>
            <label className="text-xs font-medium text-slate-700">{tl('Number', 'Número')}
              <input className={INPUT} maxLength={120} value={reference} onChange={(e) => setReference(e.target.value)} /></label>
            <label className="text-xs font-medium text-slate-700">{tl('Expires on', 'Vence el')}
              <input type="date" className={INPUT} value={expires} onChange={(e) => setExpires(e.target.value)} /></label>
          </div>
          {error && <p role="alert" className="text-red-700">{error}</p>}
          <button type="button" className={PRIMARY} disabled={busy} onClick={() => void save()}>{tl('Save', 'Guardar')}</button>
        </div>
      )}
    </li>
  );
}

export function Tracker({ canEdit }: { canEdit: boolean }) {
  const [items, setItems] = useState<JourneyItem[] | null>(null);
  const [error, setError] = useState('');
  const [title, setTitle] = useState('');
  const [type, setType] = useState('cola_application');
  const [expires, setExpires] = useState('');
  const load = useCallback(() => { dept.journey().then((r) => setItems(r.items)).catch((e) => setError(errorText(e))); }, []);
  useEffect(load, [load]);
  const add = async () => {
    try {
      await dept.createJourneyItem({ item_type: type, title: title.trim(), ...(expires ? { expires_on: expires } : {}) });
      setTitle('');
      setExpires('');
      load();
    } catch (e) {
      setError(errorText(e));
    }
  };
  const groups = new Map<string, JourneyItem[]>();
  for (const item of (items ?? []).filter((i) => i.details?.file !== 'not_needed')) {
    const name = item.brand_name || tl('Company', 'Empresa');
    groups.set(name, [...(groups.get(name) ?? []), item]);
  }
  return (
    <div className="space-y-4">
      <div>
        <h3 className="font-semibold text-slate-900">{tl('Tracker', 'Seguimiento')}</h3>
        <p className="mt-1 text-sm text-slate-600">{tl('Permits, labels, registrations and certificates. Items with an expiration date show up in your alerts before they expire.',
          'Permisos, etiquetas, registros y certificados. Los que tienen vencimiento aparecen en sus alertas antes de vencer.')}</p>
      </div>
      {canEdit && (
        <div className="grid items-end gap-3 rounded-xl border border-slate-200 p-3 sm:grid-cols-[1fr_1.5fr_auto_auto]">
          <label className="text-xs font-medium text-slate-700">{tl('Type', 'Tipo')}
            <select aria-label="Item type" className={INPUT} value={type} onChange={(e) => setType(e.target.value)}>
              {TYPES.map((t) => <option key={t} value={t}>{typeLabel(t)}</option>)}</select></label>
          <label className="text-xs font-medium text-slate-700">{tl('Name', 'Nombre')}
            <input aria-label="Title" className={INPUT} maxLength={200} value={title} placeholder={tl('e.g. NJ wholesale license', 'ej. Licencia mayorista de NJ')} onChange={(e) => setTitle(e.target.value)} /></label>
          <label className="text-xs font-medium text-slate-700">{tl('Expires on', 'Vence el')}
            <input type="date" className={INPUT} value={expires} onChange={(e) => setExpires(e.target.value)} /></label>
          <button type="button" className={PRIMARY} disabled={title.trim().length < 2} onClick={() => void add()}>{tl('Add', 'Agregar')}</button>
        </div>
      )}
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
      {items && groups.size === 0 && <p className="text-sm text-slate-600">{tl('Nothing tracked yet. Start with New products, or add a permit above.', 'Aún no hay nada. Empiece en Productos nuevos o agregue un permiso arriba.')}</p>}
      {[...groups].map(([name, list]) => (
        <section key={name}>
          <h4 className="text-sm font-semibold text-slate-700">{name}</h4>
          <ul className="divide-y divide-slate-200">
            {list.sort((a, b) => (a.details?.order ?? 99) - (b.details?.order ?? 99)).map((i) => (
              <Item key={`${i.id}-${i.status}-${i.expires_on}`} item={i} canEdit={canEdit} onSaved={load} />))}
          </ul>
        </section>
      ))}
    </div>
  );
}
