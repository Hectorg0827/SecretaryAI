import { useEffect, useRef, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { api } from '../../lib/api';
import { tl, useT } from '../../lib/i18n';
import { checkedAccess, useReportAccess, type DisplayAccess, type ReportAccess } from './useReportAccess';
import { presetRange } from './salesReport';
type Dataset = 'sales' | 'inventory' | 'customers' | 'receivables' | 'payables' | 'profitability' | 'inventory_movement' | 'inventory_valuation';
type Definition = { dataset: Dataset; columns: string[]; group_by: string | null; start: string | null; end: string | null; chart: 'table' | 'bar' };
type Catalog = { dataset: Dataset; fields: string[]; scope: string };
type Saved = { id: string; name: string; definition: Definition };
type Result = { access: DisplayAccess; columns: string[]; rows: (string | number | null)[][]; source: string; as_of: string; currency: string | null; accounting_reconciled: boolean; scope: string; basis?: string; aging_date?: string; start?: string; end?: string };
const control = 'rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm';
const dimensions = ['customer','product','brand','rep'];
const measures = ['net_sales','prior_sales','change','orders','prior_orders'];
const profitMeasures = ['product_line_sales','estimated_cost','estimated_profit','estimated_margin_pct','uncosted_lines'];
const dated = (dataset: Dataset) => dataset === 'sales' || dataset === 'profitability';
const usableProfit = (fields: string[]) => profitMeasures.filter(x=>fields.includes(x) && (!['estimated_profit','estimated_margin_pct'].includes(x) || ['product_line_sales','estimated_cost','estimated_profit'].every(y=>fields.includes(y))));
const movementFields = ['name','quantity_on_hand','billed_units_30d','cover_days','movement_status','reorder_status','reorder_point','brand','sku'];
const valuationFields = ['name','quantity_on_hand','unit_purchase_cost','estimated_stock_value','uncosted_items','brand','supplier','sku'];
const valuationGroups = ['name','brand','supplier'];
const has = (fields:string[], need:string[]) => need.every(x=>fields.includes(x));
const movementAllowed = (fields:string[])=>movementFields.filter(x=>fields.includes(x) && (!['cover_days','movement_status'].includes(x) || has(fields,['quantity_on_hand','billed_units_30d'])) && (x!=='reorder_status'||has(fields,['quantity_on_hand','reorder_point'])));
const valuationAllowed = (fields:string[], group:string|null)=> (group==='name'?valuationFields:[group??'','estimated_stock_value','uncosted_items']).filter(x=>fields.includes(x) && (!['estimated_stock_value','uncosted_items'].includes(x)||has(fields,['quantity_on_hand','unit_purchase_cost'])));
const aging = ['open_invoice_balance','not_due','overdue_1_30','overdue_31_60','overdue_61_90','overdue_91_plus','unaged'];
const billAging = ['open_bill_balance',...aging.slice(1)];
const names: Record<string,string> = { sales:'Sales',inventory:'Inventory',inventory_movement:'Inventory movement estimate',inventory_valuation:'Estimated inventory value',billed_units_30d:'Gross billed units (30 days)',cover_days:'Estimated days of cover',movement_status:'Coverage status',reorder_status:'Reorder threshold status',supplier:'Preferred supplier',unit_purchase_cost:'Current purchase cost',estimated_stock_value:'Estimated stock value',uncosted_items:'Items without value',customers:'Customers',receivables:'Open invoice aging',payables:'Open bill aging',profitability:'Estimated profitability',product_line_sales:'Product-line sales',estimated_cost:'Estimated cost',estimated_profit:'Estimated profit',estimated_margin_pct:'Estimated margin %',uncosted_lines:'Lines without cost',vendor:'Supplier',open_bill_balance:'Open bill balance',open_invoice_balance:'Open invoice balance',not_due:'Not due',overdue_1_30:'1–30 days overdue',overdue_31_60:'31–60 days overdue',overdue_61_90:'61–90 days overdue',overdue_91_plus:'91+ days overdue',unaged:'No due date',customer:'Customer',product:'Product',brand:'Brand',rep:'Representative',net_sales:'Net sales',prior_sales:'Prior-year sales',change:'Change',orders:'Orders',prior_orders:'Prior-year orders',name:'Name',sku:'SKU',quantity_on_hand:'Quantity on hand',reorder_point:'Reorder point',state:'State' };
const label = (x: string) => names[x] ?? x;
function defaultDefinition(c: Catalog): Definition {
  const [start,end] = presetRange('mtd');
  const group = (c.dataset==='inventory_valuation'?valuationGroups.filter(x=>valuationAllowed(c.fields,x).length>1):dimensions).find(x => c.fields.includes(x)) ?? null;
  const metric = measures.find(x => c.fields.includes(x) && (x !== 'change' || ['net_sales','prior_sales'].every(y => c.fields.includes(y))));
  return { dataset:c.dataset, columns:c.dataset === 'sales' ? [group,metric].filter((x): x is string => Boolean(x)) : c.dataset === 'profitability' ? [group,...usableProfit(c.fields)].filter((x): x is string => Boolean(x)) : c.dataset === 'receivables' ? ['customer',...aging].filter(x=>c.fields.includes(x)) : c.dataset === 'payables' ? ['vendor',...billAging].filter(x=>c.fields.includes(x)) : c.dataset === 'inventory_movement' ? movementAllowed(c.fields).slice(0,8) : c.dataset==='inventory_valuation' ? valuationAllowed(c.fields,group).slice(0,8) : c.fields,
    group_by:dated(c.dataset) || c.dataset==='inventory_valuation' ? group : null, start:dated(c.dataset) ? start : null, end:dated(c.dataset) ? end : null, chart:'table' };
}
function allowedColumns(c: Catalog, group: string | null) {
  if (c.dataset === 'inventory_movement') return movementAllowed(c.fields);
  if (c.dataset === 'inventory_valuation') return valuationAllowed(c.fields,group);
  if (c.dataset === 'profitability') return [group,...usableProfit(c.fields)].filter((x): x is string=>Boolean(x));
  return c.dataset === 'sales' ? [group, ...measures.filter(x => c.fields.includes(x) && (x !== 'change' || ['net_sales','prior_sales'].every(y => c.fields.includes(y))))].filter((x): x is string => Boolean(x)) : c.fields;
}
function calendarDate(value: unknown): value is string {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value) || value.startsWith('0000')) return false;
  const date = new Date(value);
  return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value;
}
function validated(raw: unknown, catalog: Catalog[]): Definition | null {
  if (!raw || typeof raw !== 'object') return null;
  const d = raw as Definition;
  const c = catalog.find(x => x.dataset === d.dataset);
  if (!c || !Array.isArray(d.columns) || !d.columns.length || d.columns.length>8 || !d.columns.every(x => c.fields.includes(x)) || new Set(d.columns).size !== d.columns.length) return null;
  if (dated(d.dataset) && (!calendarDate(d.start) || !calendarDate(d.end)
      || d.start > d.end || d.end > new Date().toISOString().slice(0, 10)
      || Date.parse(d.end) - Date.parse(d.start) > 365 * 86400000)) return null;
  if (!d.columns.every(x => allowedColumns(c,d.group_by).includes(x))) return null;
  if (d.dataset === 'sales' && (!d.group_by || !dimensions.includes(d.group_by) || !d.columns.includes(d.group_by) || !d.columns.some(x => measures.includes(x)))) return null;
  if (d.dataset === 'profitability' && (!d.group_by || !dimensions.includes(d.group_by) || !d.columns.includes(d.group_by) || !d.columns.some(x=>usableProfit(c.fields).includes(x)))) return null;
  if (d.dataset==='inventory_movement' && (!d.columns.includes('name') || d.columns.length<2)) return null;
  if (d.dataset==='inventory_valuation' && (!d.group_by || !valuationGroups.includes(d.group_by)||!d.columns.includes(d.group_by)||d.columns.length<2||d.start!==null||d.end!==null)) return null;
  if (!dated(d.dataset) && d.dataset!=='inventory_valuation' && (d.group_by !== null || d.start !== null || d.end !== null)) return null;
  if (d.dataset === 'receivables' && (!d.columns.includes('customer') || !d.columns.some(x=>aging.includes(x)))) return null;
  if (d.dataset === 'payables' && (!d.columns.includes('vendor') || !d.columns.some(x=>billAging.includes(x)))) return null;
  return { dataset:d.dataset, columns:d.columns, group_by:d.group_by, start:d.start, end:d.end, chart:d.chart === 'bar' ? 'bar' : 'table' };
}
export function ReportStudio() {
  const [params] = useSearchParams();
  const links = params.getAll('template');
  const template = links.length > 1 ? '' : links[0] ?? null;
  // Remount on link changes so a previous preview or pending download cannot follow the new link.
  return <StudioEditor key={template === null ? 'new' : 'link:' + template} template={template} />;
}

function StudioEditor({ template }: { template: string | null }) {
  useT();
  const [catalog,setCatalog] = useState<Catalog[]>([]);
  const [saved,setSaved] = useState<Saved[]>([]);
  const [draft,setDraft] = useState<Definition | null>(null);
  const [name,setName] = useState('');
  const [id,setId] = useState<string | null>(null);
  const [result,setResult] = useState<Result | null>(null);
  const [message,setMessage] = useState('');
  const [loading,setLoading] = useState(true);
  const [busy,setBusy] = useState(false);
  const generation = useRef(0);
  const mounted = useRef(false);
  const identity = useRef(localStorage.getItem('secretary_token'));
  const [sessionChanged, setSessionChanged] = useState(false);
  const active = () => mounted.current && localStorage.getItem('secretary_token') === identity.current;
  useEffect(() => {
    mounted.current = true;
    let cancelled = false;
    const current = () => !cancelled && localStorage.getItem('secretary_token') === identity.current;
    const run = async () => {
      try {
        const c = await api.get<{datasets:Catalog[]}>('/api/report-studio/catalog');
        if (!current()) return;
        setCatalog(c.datasets);
        if (template === null) {
          setDraft(c.datasets[0] ? defaultDefinition(c.datasets[0]) : null);
        } else {
          let input: unknown = null;
          try { input = JSON.parse(template); } catch { /* show unavailable below */ }
          const shared = validated(input, c.datasets);
          if (shared) setDraft(shared);
          else setMessage(tl('This shared report is invalid or unavailable for your account.', 'Este informe compartido no es válido o no está disponible para tu cuenta.'));
        }
        const s = await api.get<{reports:Saved[]}>('/api/report-studio/saved');
        if (current()) setSaved(s.reports);
      } catch { if (current()) setMessage(previous => previous || tl('Report Studio access or storage is unavailable.', 'Acceso o almacenamiento no disponible.')); }
      finally {
        if (!cancelled) {
          if (!current()) setSessionChanged(true);
          setLoading(false);
        }
      }
    };
    void run();
    return () => { cancelled = true; mounted.current = false; };
  }, [template]);
  // Never keep a preview across tab/session changes, or indefinitely after a grant may have changed.
  useEffect(()=>{
    const clear=()=>{generation.current++;setResult(null);};
    const visibility=()=>{if(document.visibilityState==='hidden')clear();};
    const storage=(e:StorageEvent)=>{if(e.key===null || e.key==='secretary_token'){clear();setSessionChanged(true);}};
    document.addEventListener('visibilitychange',visibility);
    window.addEventListener('storage',storage);
    return ()=>{document.removeEventListener('visibilitychange',visibility);window.removeEventListener('storage',storage);};
  },[]);
  useEffect(()=>{
    if(!result)return;
    const timer=window.setTimeout(()=>{generation.current++;setResult(null);setMessage(tl('Preview expired. Run the report again to verify current permissions.','La vista previa venció. Ejecuta el informe para verificar permisos actuales.'));},120000);
    return ()=>window.clearTimeout(timer);
  },[result]);
  useReportAccess(result?.access, () => {
    generation.current++;
    setResult(null);
    setMessage(tl('Access changed or could not be verified. Run the report again.', 'El acceso cambió o no se pudo verificar. Vuelve a ejecutar el informe.'));
  });
  const change = (next: Definition) => { generation.current++; setDraft(next); setResult(null); setMessage(''); };
  const c = catalog.find(x => x.dataset === draft?.dataset);
  const valid = validated(draft,catalog);
  const reloadSaved = async () => { const s = await api.get<{reports:Saved[]}>('/api/report-studio/saved'); if (active()) setSaved(s.reports); };
  const run = async (kind: 'preview' | 'csv' | 'xlsx' | 'pdf') => {
    if (!valid || busy) return;
    const ticket = ++generation.current;
    setBusy(true); setMessage(''); setResult(null);
    try {
      if (kind === 'preview') {
        const sent = Date.now();
        const r = await api.post<Omit<Result, 'access'> & { access: ReportAccess }>('/api/report-studio/preview',valid);
        if (active() && ticket === generation.current) {
          setResult({ ...r, access: checkedAccess(r.access, valid.dataset, sent) });
        }
      } else {
        const f = await api.post<{filename:string;mime:string;content_base64:string}>('/api/report-studio/export',{definition:valid,format:kind});
        if (!active() || ticket !== generation.current) return;
        const bytes = Uint8Array.from(atob(f.content_base64), x => x.charCodeAt(0));
        const url = URL.createObjectURL(new Blob([bytes],{type:f.mime}));
        try { const a = document.createElement('a'); a.href = url; a.download = f.filename; a.click(); }
        finally { URL.revokeObjectURL(url); }
        setMessage(tl('Download requested.', 'Descarga solicitada.'));
      }
    } catch { if (active() && ticket === generation.current) setMessage(tl('Report unavailable, incomplete, or permission changed. No results retained.', 'Informe incompleto, no disponible o permiso modificado. No se guardaron resultados.')); }
    finally { if (mounted.current) setBusy(false); }
  };
  const save = async () => {
    if (!valid || !name.trim() || busy) return;
    setBusy(true);
    try {
      const body = { name:name.trim(), definition:valid };
      const r = id ? await api.put<{id:string}>(`/api/report-studio/saved/${id}`,body) : await api.post<{id:string}>('/api/report-studio/saved',body);
      if (active()) { setId(r.id); await reloadSaved(); setMessage(tl('Report definition saved to your account.', 'Configuración guardada en tu cuenta.')); }
    } catch { if (active()) setMessage(tl('Report could not be saved.', 'No se pudo guardar.')); }
    finally { if (mounted.current) setBusy(false); }
  };
  const remove = async (report: Saved) => {
    setBusy(true);
    try { await api.delete(`/api/report-studio/saved/${report.id}`); if (active()) { if (id===report.id) { setId(null); setName(''); } await reloadSaved(); } }
    catch { if (active()) setMessage(tl('Report could not be deleted.', 'No se pudo eliminar.')); }
    finally { if (mounted.current) setBusy(false); }
  };
  const link = valid ? new URL('/insights/report-studio?template='+encodeURIComponent(JSON.stringify(valid)),window.location.origin).toString() : '';
  const metric = result?.columns.findIndex(x=> draft?.dataset==='inventory_movement'?x==='cover_days':draft?.dataset==='inventory_valuation'?x==='estimated_stock_value':measures.includes(x) || profitMeasures.includes(x) || aging.includes(x) || billAging.includes(x) || x === 'quantity_on_hand') ?? -1;
  const bars = result && metric >= 0 ? result.rows.filter(row=>row[metric]!==null).slice(0,12).map(row=>({label:String(row[Math.max(0,result.columns.indexOf(draft?.group_by ?? (draft?.dataset==='payables'?'vendor':draft?.dataset==='inventory_movement'?'name':'customer')))]??''),value:Number(row[metric])})).filter(r=>Number.isFinite(r.value)) : [];
  const max = Math.max(1,...bars.map(x=>Math.abs(x.value)));
  if (sessionChanged || localStorage.getItem('secretary_token') !== identity.current) {
    return <main className="p-6"><p role="status">{tl('Your session changed. Reload to verify access.', 'Tu sesión cambió. Vuelve a cargar para verificar el acceso.')}</p>
      <button type="button" className={control} onClick={()=>window.location.reload()}>{tl('Reload','Volver a cargar')}</button>
    </main>;
  }
  return <main className="mx-auto max-w-screen-xl space-y-4 p-4 sm:p-6">
    <header><Link to="/insights/secure-overview" className="mr-3 text-sm text-blue-700">{tl('Verified overview', 'Resumen verificado')}</Link><Link to="/insights" className="text-sm text-blue-700">{tl('← Command center','← Centro de control')}</Link><h1 className="mt-2 text-2xl font-semibold text-slate-900">{tl('Report Studio','Estudio de informes')}</h1></header>
    {loading && <p role="status">{tl('Checking source permissions…','Verificando permisos…')}</p>}
    {message && <p role="status" className="rounded-lg border border-slate-200 bg-white p-3 text-sm">{message}</p>}
    {!loading && !catalog.length && <p className="rounded-lg border border-slate-200 bg-white p-4 text-sm">{tl('No verified QuickBooks reporting grants are available for your account. Contact your QuickBooks administrator.','No hay permisos de informes de QuickBooks verificados para tu cuenta. Contacta al administrador.')}</p>}
    {!loading && !draft && catalog.length > 0 && <Link className={control} to="/insights/report-studio">{tl('Start a new report','Crear un informe')}</Link>}
    {draft && c && <section className="space-y-4 rounded-xl border border-slate-200 bg-white p-4">
      <div className="flex flex-wrap justify-between gap-3"><h2 className="font-semibold">{tl('Build your report','Crea tu informe')}</h2><span className="text-xs text-slate-600">{tl('Verified source scope','Alcance verificado')}: {c.scope}</span></div>
      <fieldset disabled={busy} className="space-y-3">
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="grid gap-1 text-sm">{tl('Dataset','Datos')}<select className={control} value={draft.dataset} onChange={e=>{ const selected=catalog.find(x=>x.dataset===e.target.value); if(selected){setId(null);setName('');change(defaultDefinition(selected));} }}>{catalog.map(x=><option key={x.dataset} value={x.dataset}>{label(x.dataset)}</option>)}</select></label>
          <label className="grid gap-1 text-sm">{tl('Report name','Nombre')}<input className={control} maxLength={100} value={name} onChange={e=>setName(e.target.value)} /></label>
        </div>
        {dated(draft.dataset) && <div className="grid gap-3 sm:grid-cols-3">
          <label className="grid gap-1 text-sm">{tl('Group by','Agrupar por')}<select className={control} value={draft.group_by??''} onChange={e=>change({...draft,group_by:e.target.value,columns:[e.target.value,...draft.columns.filter(x=>(draft.dataset==='profitability'?profitMeasures:measures).includes(x))]})}>{dimensions.filter(x=>c.fields.includes(x)).map(x=><option key={x} value={x}>{label(x)}</option>)}</select></label>
          <label className="grid gap-1 text-sm">{tl('Start','Inicio')}<input type="date" className={control} value={draft.start??''} onChange={e=>change({...draft,start:e.target.value})}/></label>
          <label className="grid gap-1 text-sm">{tl('End','Fin')}<input type="date" className={control} value={draft.end??''} onChange={e=>change({...draft,end:e.target.value})}/></label>
        </div>}
        {draft.dataset==='receivables' && <p className="text-xs text-slate-600">{tl('Current unpaid invoices only. Excludes unapplied credits and other ledger receivables; missing due dates appear under No due date.','Solo facturas impagas actuales. Excluye créditos no aplicados y otras cuentas por cobrar; sin fecha de vencimiento se indica por separado.')}</p>}
        {draft.dataset==='payables' && <p className="text-xs text-slate-600">{tl('Current unpaid supplier bills only. Excludes unapplied vendor credits and other ledger payables; missing due dates appear separately.','Solo facturas de proveedores impagas. Excluye créditos no aplicados y otras cuentas por pagar; sin fecha de vencimiento se indica por separado.')}</p>}
        {draft.dataset==='profitability' && <p className="text-xs text-slate-600">{tl('Estimated product-line profit using current purchase cost, not historical COGS. Excludes document discounts, freight and other adjustments. Credits assume a cost reversal for observed quantities. Missing cost or quantity leaves estimates blank.','Utilidad estimada por línea con costo de compra actual, no costo histórico. Excluye descuentos generales, flete y otros ajustes. Los créditos asumen reversión de costo según cantidad observada. Sin costo o cantidad no hay estimación.')}</p>}
        {draft.dataset==='inventory_movement' && <p className="text-xs text-slate-600">{tl('Current active inventory and gross positive billed units for the last 30 completed UTC days. Not shipments or net movements; no recorded billing is not proof of dead stock. Coverage is an estimate; threshold status is not a purchase order.','Inventario activo y unidades facturadas positivas de los últimos 30 días UTC completos. No son envíos ni movimientos netos. Cobertura estimada; no genera órdenes de compra.')}</p>}
        {draft.dataset==='inventory_valuation' && <><p className="text-xs text-slate-600">{tl('Current purchase cost × nonnegative on-hand quantity; not ledger value. Groups with unavailable cost or negative stock are blank. Supplier means preferred supplier.','Costo de compra actual × inventario no negativo; no valor contable. Grupos con costo desconocido o existencias negativas quedan en blanco. Proveedor preferido.')}</p><label className="grid gap-1 text-sm">{tl('Group by','Agrupar por')}<select className={control} value={draft.group_by??''} onChange={e=>change({...draft,group_by:e.target.value,columns:valuationAllowed(c.fields,e.target.value).slice(0,8)})}>{valuationGroups.filter(x=>c.fields.includes(x)&&valuationAllowed(c.fields,x).length>1).map(x=><option key={x} value={x}>{label(x)}</option>)}</select></label></>}
        <div><h3 className="mb-2 text-sm font-medium">{tl('Columns','Columnas')}</h3><div className="flex flex-wrap gap-3">{allowedColumns(c,draft.group_by).map(x=><label key={x} className="inline-flex items-center gap-1 text-sm"><input type="checkbox" disabled={x===draft.group_by || (draft.dataset==='inventory_movement'&&x==='name') || (draft.columns.length>=8&&!draft.columns.includes(x)) || (draft.dataset==='receivables' && x==='customer') || (draft.dataset==='payables' && x==='vendor')} checked={draft.columns.includes(x)} onChange={e=>change({...draft,columns:e.target.checked?[...draft.columns,x]:draft.columns.filter(y=>y!==x)})}/>{label(x)}</label>)}</div></div>
        <label className="inline-flex items-center gap-2 text-sm">{tl('Display','Vista')}<select className={control} value={draft.chart} onChange={e=>change({...draft,chart:e.target.value as Definition['chart']})}><option value="table">{tl('Table','Tabla')}</option><option value="bar">{tl('Table + chart','Tabla y gráfico')}</option></select></label>
        <div className="flex flex-wrap gap-2">
          <button type="button" disabled={!valid} className="rounded-lg bg-blue-700 px-3 py-2 text-sm text-white disabled:opacity-50" onClick={()=>void run('preview')}>{tl('Run report','Ejecutar')}</button>
          <button type="button" className={control} disabled={!valid||!name.trim()} onClick={()=>void save()}>{tl('Save report','Guardar')}</button>
          <button type="button" className={control} disabled={!valid} onClick={()=>void run('csv')}>CSV</button>
          <button type="button" className={control} disabled={!valid} onClick={()=>void run('xlsx')}>Excel</button>
          <button type="button" className={control} disabled={!valid} onClick={()=>void run('pdf')}>PDF</button>
          <button type="button" className={control} disabled={!link} onClick={()=>{if(!navigator.clipboard){setMessage(tl('Clipboard unavailable. Use Email link.','Portapapeles no disponible. Usa Enviar enlace.'));return;}void navigator.clipboard.writeText(link).then(()=>setMessage(tl('Template link copied. Recipient permissions apply.','Enlace copiado. Se aplican los permisos del destinatario.'))).catch(()=>setMessage(tl('Could not copy link.','No se pudo copiar.')));}}>{tl('Share template','Compartir plantilla')}</button>
          {link && <a className={control} href={'mailto:?subject=Lion%20BI%20report&body='+encodeURIComponent(link)}>{tl('Email link','Enviar enlace')}</a>}
        </div>
      </fieldset>
    </section>}
    {result && <section className="space-y-3 rounded-xl border border-slate-200 bg-white p-4">
      <div className="flex flex-wrap justify-between gap-2"><h2 className="font-semibold">{tl('Report results','Resultados')}</h2><span className="text-xs text-slate-600">{result.source} · {result.as_of} · {result.currency??''} · {tl('Not GL-reconciled','Sin conciliación contable')}</span></div>
      {result.basis==='open_invoices_only_not_ledger_ar' && <p className="text-xs text-slate-600">{tl('Open invoices only, not ledger accounts receivable. Aging date:','Solo facturas abiertas, no cuentas por cobrar del libro mayor. Fecha:')} {result.aging_date}</p>}
      {result.basis==='open_bills_only_not_ledger_ap' && <p className="text-xs text-slate-600">{tl('Open bills only, not ledger accounts payable. Aging date:','Solo facturas de proveedores abiertas, no cuentas por pagar del libro mayor. Fecha:')} {result.aging_date}</p>}
      {result.basis==='product_lines_current_purchase_cost_estimate' && <p className="text-xs text-slate-600">{tl('Estimated using current purchase cost; not ledger COGS. Product lines only.','Estimado con costo de compra actual, no costo contable. Solo líneas de productos.')}</p>}
      {result.basis==='active_items_gross_billed_units_30_completed_days' && <p className="text-xs text-slate-600">{tl('Gross billed units, not shipments; QBO native item units. Completed UTC period:','Unidades facturadas, no envíos; unidades nativas de QBO. Período UTC:')} {result.start} – {result.end}</p>}
      {result.basis==='active_items_current_purchase_cost_estimate' && <p className="text-xs text-slate-600">{tl('Estimated current purchase-cost value, not ledger valuation.','Valor estimado al costo de compra actual, no valoración contable.')}</p>}
      {draft?.chart==='bar' && bars.length>0 && <div className="space-y-2">{bars.map((b,i)=><div key={i} className="flex items-center gap-2 text-xs"><span className="w-28 truncate" title={b.label}>{b.label}</span><div className="min-w-0 flex-1 rounded bg-slate-100"><div className={b.value<0?'h-3 rounded bg-red-600':'h-3 rounded bg-blue-700'} style={{width:Math.abs(b.value)/max*100+'%'}} /></div><span className="tabular-nums">{b.value.toLocaleString()}</span></div>)}</div>}
      <div className="max-h-[480px] overflow-auto"><table className="w-full text-sm"><thead className="sticky top-0 bg-slate-50"><tr>{result.columns.map(x=><th key={x} className="p-2 text-left">{label(x)}</th>)}</tr></thead><tbody>{result.rows.map((row,i)=><tr key={i} className="border-t border-slate-100">{row.map((v,j)=><td key={j} className="p-2">{v??'—'}</td>)}</tr>)}</tbody></table>{!result.rows.length && <p className="p-3 text-sm">{tl('No matching records.','No hay registros.')}</p>}</div>
    </section>}
    <section className="space-y-2"><h2 className="font-semibold">{tl('My cloud-saved reports','Mis informes guardados en la nube')}</h2>{saved.map(r=><div key={r.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-white p-3"><button type="button" className="font-medium text-blue-700" disabled={busy} onClick={()=>{const d=validated(r.definition,catalog);if(d){setId(r.id);setName(r.name);change(d);}}}>{r.name}</button><button type="button" className="text-sm text-slate-600" disabled={busy} onClick={()=>void remove(r)}>{tl('Delete','Eliminar')}</button></div>)}</section>
  </main>;
}
