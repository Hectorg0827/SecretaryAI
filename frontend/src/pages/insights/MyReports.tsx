import { useEffect, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { Download, Link2, Mail, Pencil, Plus, Trash2 } from 'lucide-react';
import { api } from '../../lib/api';
import { tl, useT } from '../../lib/i18n';
import { preferenceKey } from './ReportCommandCenter';
import { EMPTY_FILTERS, groupRows, PRESET_LABELS, presetRange, rowView, toCsv, type GroupBy, type Preset, type ReportData, type View } from './salesReport';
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
/** A share link contains configuration only, never data, token, tenant ID, name, or entity filters. */
export function sharedReportHref(r: Config) { return reportHref({ ...r, filters: {} }); }
type ExportData = ReportData & { source?: string; quality?: { lines_skipped?: number }; rep_field?: string };
export function reportCsv(data: ExportData, r: Config, start: string, end: string) {
  if (r.slug !== 'sales-report' || data.source !== 'connected_data' || data.quality?.lines_skipped !== 0
    || data.period?.start !== start || data.period?.end !== end || !Array.isArray(data.facts)
    || ((r.by === 'rep' || r.filters.rep) && data.rep_field !== 'configured')) return null;
  const rows = groupRows(data, r.by, { ...EMPTY_FILTERS, ...r.filters }).filter(row => r.show === 'all' || rowView(row) === r.show);
  return toCsv(rows, r.by);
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
  const [downloading, setDownloading] = useState<string | null>(null);
  const mounted = useRef(false);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  const share = (r: Config) => new URL(sharedReportHref(r), window.location.origin).toString();
  const copy = async (r: Config) => {
    try { await navigator.clipboard.writeText(share(r)); setMessage(tl('Report template link copied. Recipient must sign in.', 'Enlace de plantilla copiado. El destinatario debe iniciar sesión.')); }
    catch { setMessage(tl('Could not copy the link; use Email link.', 'No se pudo copiar el enlace; usa Enviar enlace.')); }
  };
  const emailLink = (r: Config) => 'mailto:?subject=' + encodeURIComponent('Lion BI report') + '&body=' + encodeURIComponent(tl('Open this report template in Lion BI using your own account and permissions: ', 'Abre esta plantilla en Lion BI con tu propia cuenta y permisos: ') + share(r));
  const download = async (r: Config) => {
    if (r.slug !== 'sales-report' || !allowed.includes(r.slug) || downloading) return;
    const token = localStorage.getItem('secretary_token');
    if (!token || !savedReportKey(token)) return;
    const [start, end] = r.period === 'custom' ? [r.from, r.to] : presetRange(r.period);
    if (!validDate(start) || !validDate(end) || start > end) return;
    setDownloading(r.id); setMessage('');
    try {
      const data = await api.get<ExportData>('/api/insights/sales-report?' + new URLSearchParams({ start, end, refresh: 'true' }));
      if (!mounted.current || localStorage.getItem('secretary_token') !== token) return;
      const csv = reportCsv(data, r, start, end);
      if (csv === null) throw new Error('Unavailable');
      const url = URL.createObjectURL(new Blob([csv], { type: 'text/csv;charset=utf-8' }));
      try { const a = document.createElement('a'); a.href = url; a.download = 'lionbi-sales-' + start + '-to-' + end + '.csv'; a.click(); }
      finally { URL.revokeObjectURL(url); }
      setMessage(tl('Download requested.', 'Descarga solicitada.'));
    } catch { if (mounted.current) setMessage(tl('Report unavailable or incomplete. No file was generated.', 'Informe no disponible o incompleto. No se generó ningún archivo.')); }
    finally { if (mounted.current) setDownloading(null); }
  };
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
      <div><Link to="/insights/report-studio" className="text-sm font-medium text-blue-700">{tl('Open Report Studio', 'Abrir estudio de informes')}</Link><br /><Link to="/insights" className="text-sm text-blue-700">{tl('← Command center', '← Centro de control')}</Link><h1 className="mt-2 text-2xl font-semibold text-slate-900">{tl('My reports', 'Mis informes')}</h1></div>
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
        <div className="flex flex-wrap items-center gap-2"><Link to={reportHref(r)} className="mr-auto text-sm font-medium text-blue-700">{tl('Open', 'Abrir')}</Link><button type="button" className={control} aria-label={tl('Edit', 'Editar') + ' ' + r.name} onClick={() => setDraft(r)}><Pencil size={15} /></button><button type="button" className={control} aria-label={tl('Delete', 'Eliminar') + ' ' + r.name} onClick={() => { if (draft?.id === r.id) setDraft(null); persist(visible.filter(x => x.id !== r.id)); }}><Trash2 size={15} /></button></div>
        <div className="flex flex-wrap gap-2 border-t border-slate-100 pt-2">
          {r.slug === 'sales-report' && <button type="button" className={control + ' inline-flex items-center gap-1'} disabled={downloading !== null || !key} onClick={() => void download(r)}><Download size={14} />{downloading === r.id ? tl('Preparing…', 'Preparando…') : tl('Download CSV', 'Descargar CSV')}</button>}
          <button type="button" className={control + ' inline-flex items-center gap-1'} onClick={() => void copy(r)}><Link2 size={14} />{tl('Share template', 'Compartir plantilla')}</button>
          <a className={control + ' inline-flex items-center gap-1'} href={emailLink(r)}><Mail size={14} />{tl('Email link', 'Enviar enlace')}</a>
        </div>
        {groups.some(f => r.filters[f]) && <p className="text-xs text-slate-600">{tl('Shared templates omit entity filters; the CSV retains your filters.', 'Las plantillas compartidas omiten filtros de entidades; el CSV conserva tus filtros.')}</p>}
      </article>)}
      {!visible.length && <p className="text-sm text-slate-600">{tl('No saved reports yet. Create one from your available reports.', 'Aún no hay informes guardados. Crea uno de los informes disponibles.')}</p>}
    </section>
    <p className="text-xs text-slate-600">{tl('Private to your account on this device. Saved configurations contain no report results and do not grant access.', 'Privado para tu cuenta en este dispositivo. Las configuraciones no contienen resultados ni conceden acceso.')}</p>
  </main>;
}
