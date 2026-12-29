import { useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { Pencil, Plus, Trash2 } from 'lucide-react';
import { tl, useT } from '../../lib/i18n';
import { preferenceKey } from './ReportCommandCenter';
import { PRESET_LABELS, presetRange, type GroupBy, type Preset, type View } from './salesReport';
import type { InsightModule } from './registry';
const groups: GroupBy[] = ['customer', 'brand', 'product', 'rep'];
const views: View[] = ['all', 'growing', 'down', 'new', 'stopped'];
const periods = Object.keys(PRESET_LABELS) as Preset[];
const control = 'rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm';
type Config = { id: string; name: string; slug: string; period: Preset; by: GroupBy; show: View; from: string; to: string; filters: Partial<Record<GroupBy, string>> };
const pick = <T extends string>(v: unknown, options: readonly T[], fallback: T): T => options.includes(v as T) ? v as T : fallback;
const validDate = (v: unknown): v is string => typeof v === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(v) && Number.isFinite(Date.parse(v)) && new Date(v).toISOString().slice(0, 10) === v;
const str = (x: unknown, max: number) => typeof x === 'string' ? x.slice(0, max) : '';
function normalize(raw: unknown, allowed: string[]): Config | null {
  if (!raw || typeof raw !== 'object') return null;
  const r = raw as Partial<Config>;
  if (!r.slug || !allowed.includes(r.slug)) return null;
  const [start, end] = presetRange('mtd');
  const filters: Config['filters'] = {};
  if (r.slug === 'sales-report') for (const f of groups) { const v = str(r.filters?.[f], 180); if (v) filters[f] = v; }
  return { id: str(r.id, 100), name: str(r.name, 100).trim(), slug: r.slug,
    period: pick(r.period, periods, 'ytd'), by: pick(r.by, groups, 'customer'), show: pick(r.show, views, 'all'),
    from: validDate(r.from) ? r.from : start, to: validDate(r.to) ? r.to : end, filters };
}
export function savedReportKey(token: string) { const key = preferenceKey(token); return key ? key.replace('report-layout', 'my-reports') : null; }
export function cleanReports(raw: unknown, allowed: string[]): Config[] {
  if (!Array.isArray(raw)) return [];
  const seen = new Set<string>();
  return raw.slice(0, 50).flatMap(v => {
    const r = normalize(v, allowed);
    if (!r || !r.id || !r.name || seen.has(r.id) || (r.period === 'custom' && r.from > r.to)) return [];
    seen.add(r.id); return [r];
  });
}
export function reportHref(r: Config) {
  if (r.slug !== 'sales-report') return '/insights/' + encodeURIComponent(r.slug);
  const params = new URLSearchParams({ period: r.period, by: r.by, show: r.show });
  if (r.period === 'custom') { params.set('from', r.from); params.set('to', r.to); }
  for (const f of groups) if (r.filters[f]) params.set(f, r.filters[f]!);
  return '/insights/sales-report?' + params.toString();
}
function read(key: string | null, allowed: string[]) {
  try { return cleanReports(key ? JSON.parse(localStorage.getItem(key) ?? '[]') : [], allowed); } catch { return []; }
}
export function MyReports({ modules }: { modules: InsightModule[] }) {
  useT();
  const [params] = useSearchParams();
  const allowed = modules.map(m => m.meta.slug);
  const key = savedReportKey(localStorage.getItem('secretary_token') ?? '');
  const blank = () => normalize({ slug: allowed.includes('sales-report') ? 'sales-report' : allowed[0] }, allowed);
  const [saved, setSaved] = useState(() => read(key, allowed));
  const [draft, setDraft] = useState<Config | null>(() => params.get('template') === 'sales-report'
    ? normalize({ slug: 'sales-report', period: params.get('period'), by: params.get('by'), show: params.get('show'),
        from: params.get('from'), to: params.get('to'), filters: Object.fromEntries(groups.map(f => [f, params.get(f)])) }, allowed) : null);
  const [message, setMessage] = useState('');
  const visible = cleanReports(saved, allowed);
  const change = (patch: Partial<Config>) => setDraft(d => d ? { ...d, ...patch } : d);
  const persist = (next: Config[]) => {
    setSaved(next);
    try { if (!key) throw new Error(); localStorage.setItem(key, JSON.stringify(next)); setMessage(tl('Saved on this device.', 'Guardado en este dispositivo.')); }
    catch { setMessage(tl('Available for this session only; device storage is unavailable.', 'Disponible solo en esta sesión; almacenamiento no disponible.')); }
  };
  const save = () => {
    const r = normalize(draft, allowed);
    if (!r || !r.name || (r.period === 'custom' && r.from > r.to)) return;
    const id = r.id || crypto.randomUUID();
    if (!r.id && visible.length >= 50) { setMessage(tl('Remove a saved report first (limit 50).', 'Elimina un informe primero (límite de 50).')); return; }
    persist([...visible.filter(x => x.id !== id), { ...r, id }]); setDraft(null);
  };
  const groupName = (v: GroupBy) => ({ customer: tl('Customer', 'Cliente'), brand: tl('Brand', 'Marca'), product: tl('Product', 'Producto'), rep: tl('Rep', 'Vendedor') }[v]);
  const viewName = (v: View) => ({ all: tl('All', 'Todos'), growing: tl('Growing', 'Suben'), down: tl('Declining', 'Bajan'), new: tl('New', 'Nuevos'), stopped: tl('Stopped ordering', 'Sin pedidos') }[v]);
  return <main className="mx-auto max-w-screen-xl space-y-4 p-4 sm:p-6">
    <header className="flex flex-wrap items-center justify-between gap-3">
      <div><Link to="/insights" className="text-sm text-blue-700">{tl('← Command center', '← Centro de control')}</Link><h1 className="mt-2 text-2xl font-semibold text-slate-900">{tl('My reports', 'Mis informes')}</h1></div>
      <button type="button" disabled={!allowed.length} className="inline-flex items-center gap-2 rounded-lg bg-blue-700 px-3 py-2 text-sm font-medium text-white disabled:opacity-50" onClick={() => { setMessage(''); setDraft(blank()); }}><Plus size={16} />{tl('Create report', 'Crear informe')}</button>
    </header>
    {message && <p role="status" className="text-sm text-slate-600">{message}</p>}
    {draft && allowed.includes(draft.slug) && <form className="space-y-4 rounded-xl border border-slate-200 bg-white p-4" onSubmit={e => { e.preventDefault(); save(); }}>
      <h2 className="font-semibold">{draft.id ? tl('Edit report', 'Editar informe') : tl('New report', 'Nuevo informe')}</h2>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="grid gap-1 text-sm">{tl('Report name', 'Nombre del informe')}<input className={control} required maxLength={100} value={draft.name} onChange={e => change({ name: e.target.value })} placeholder={tl('e.g. Quarterly brand performance', 'Ej. Ventas trimestrales por marca')} /></label>
        <label className="grid gap-1 text-sm">{tl('Report type', 'Tipo de informe')}<select className={control} value={draft.slug} onChange={e => change({ slug: e.target.value, filters: {} })}>{modules.map(m => <option key={m.meta.slug} value={m.meta.slug}>{m.meta.title}</option>)}</select></label>
      </div>
      {draft.slug === 'sales-report' ? <>
        <div className="grid gap-3 sm:grid-cols-3">
          <label className="grid gap-1 text-sm">{tl('Period', 'Período')}<select className={control} value={draft.period} onChange={e => change({ period: e.target.value as Preset })}>{periods.map(p => <option key={p} value={p}>{PRESET_LABELS[p]}</option>)}</select></label>
          <label className="grid gap-1 text-sm">{tl('Group by', 'Agrupar por')}<select className={control} value={draft.by} onChange={e => change({ by: e.target.value as GroupBy })}>{groups.map(g => <option key={g} value={g}>{groupName(g)}</option>)}</select></label>
          <label className="grid gap-1 text-sm">{tl('Show', 'Mostrar')}<select className={control} value={draft.show} onChange={e => change({ show: e.target.value as View })}>{views.map(v => <option key={v} value={v}>{viewName(v)}</option>)}</select></label>
        </div>
        {draft.period === 'custom' && <div className="grid gap-3 sm:grid-cols-2"><label className="grid gap-1 text-sm">{tl('From', 'Desde')}<input type="date" required value={draft.from} onChange={e => change({ from: e.target.value })} className={control} /></label><label className="grid gap-1 text-sm">{tl('To', 'Hasta')}<input type="date" required min={draft.from} value={draft.to} onChange={e => change({ to: e.target.value })} className={control} /></label></div>}
        <p className="text-xs text-slate-600">{tl('Open the preview to filter specific customers, brands, products or reps, then use Save as my report to retain that view.', 'Abre la vista previa para filtrar clientes, marcas, productos o vendedores y guarda esa vista.')}</p>
        {groups.some(f => draft.filters[f]) && <div className="flex flex-wrap items-center gap-2 text-sm">{groups.filter(f => draft.filters[f]).map(f => <button key={f} type="button" className={control} onClick={() => change({ filters: { ...draft.filters, [f]: undefined } })}>{groupName(f)}: {draft.filters[f]} ×</button>)}</div>}
      </> : <p className="text-xs text-slate-600">{tl('This report is saved as a shortcut; its existing controls are available when opened.', 'Este informe se guarda como acceso directo; sus controles están disponibles al abrirlo.')}</p>}
      <div className="flex flex-wrap gap-2"><button type="submit" disabled={!draft.name.trim() || (draft.period === 'custom' && (!validDate(draft.from) || !validDate(draft.to) || draft.from > draft.to))} className="rounded-lg bg-blue-700 px-3 py-2 text-sm text-white disabled:opacity-50">{tl('Save report', 'Guardar informe')}</button><Link to={reportHref(draft)} className={control}>{tl('Preview', 'Vista previa')}</Link><button type="button" className={control} onClick={() => setDraft(null)}>{tl('Cancel', 'Cancelar')}</button></div>
    </form>}
    <section className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3" aria-label={tl('Saved reports', 'Informes guardados')}>
      {visible.map(r => <article key={r.id} className="min-w-0 space-y-2 rounded-xl border border-slate-200 bg-white p-4">
        <Link to={reportHref(r)} className="block break-words font-semibold text-slate-900 hover:text-blue-700">{r.name}</Link>
        <p className="text-xs text-slate-600">{modules.find(m => m.meta.slug === r.slug)?.meta.title}{r.slug === 'sales-report' && (' · ' + PRESET_LABELS[r.period] + ' · ' + groupName(r.by) + ' · ' + viewName(r.show))}</p>
        <div className="flex items-center gap-2"><Link to={reportHref(r)} className="mr-auto text-sm font-medium text-blue-700">{tl('Open', 'Abrir')}</Link><button type="button" className={control} aria-label={tl('Edit', 'Editar') + ' ' + r.name} onClick={() => setDraft(r)}><Pencil size={15} /></button><button type="button" className={control} aria-label={tl('Delete', 'Eliminar') + ' ' + r.name} onClick={() => { if (draft?.id === r.id) setDraft(null); persist(visible.filter(x => x.id !== r.id)); }}><Trash2 size={15} /></button></div>
      </article>)}
      {!visible.length && <p className="text-sm text-slate-600">{tl('No saved reports yet. Create one from your available reports.', 'Aún no hay informes guardados. Crea uno de los informes disponibles.')}</p>}
    </section>
    <p className="text-xs text-slate-600">{tl('Private to your account on this device. Saved configurations contain no report results and do not grant access.', 'Privado para tu cuenta en este dispositivo. Las configuraciones no contienen resultados ni conceden acceso.')}</p>
  </main>;
}
