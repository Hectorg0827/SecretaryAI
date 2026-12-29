import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../../lib/api';
import { tl, useT, formatCurrency, formatNumber } from '../../lib/i18n';

type Goal = {target:string|null; remaining:string|null; attainment_pct:string|null; status:string};
type Overview = {ytd:string;qtd:string;mtd:string;prior_ytd:string|null;orders_ytd:number|null;monthly:{month:string;sales:string}[];goals:{ytd:Goal;qtd:Goal};currency:string;scope:string;source:string;as_of:string;accounting_reconciled:boolean};
const card = 'rounded-xl border border-slate-200 bg-white p-4';
const button = 'rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm';
const layoutKey = (identity:string) => 'lionbi.verified.overview.'+identity;
type Widget = 'kpis'|'goals'|'trend';
const all:Widget[]=['kpis','goals','trend'];
export function VerifiedOverview({identity}:{identity:string|null}) {
  const {lang}=useT();
  const [data,setData]=useState<Overview|null>(null);
  const [error,setError]=useState(false);
  const [loading,setLoading]=useState(true);
  const [version,setVersion]=useState(0);
  const [customize,setCustomize]=useState(false);
  const [widgets,setWidgets]=useState<Widget[]>(()=>{
    try {const raw:unknown=JSON.parse(identity ? localStorage.getItem(layoutKey(identity))??'null':'null');return Array.isArray(raw)?all.filter(w=>raw.includes(w)):all;}catch{return all;}
  });
  const toggle=(w:Widget)=>setWidgets(prev=>{
    const next=prev.includes(w)?prev.filter(x=>x!==w):all.filter(x=>x===w||prev.includes(x));
    if(identity) {try { localStorage.setItem(layoutKey(identity),JSON.stringify(next)); } catch {/* optional preference */}}
    return next;
  });
  useEffect(()=>{
    let active=true;
    const token=localStorage.getItem('secretary_token');
    void api.get<Overview>('/api/report-studio/overview').then(r=>{
      if(active&&localStorage.getItem('secretary_token')===token)setData(r);
      else if(active)setError(true);
    }).catch(()=>{if(active)setError(true);}).finally(()=>{if(active)setLoading(false);});
    return ()=>{active=false;};
  },[version,identity]);
  // Clear data before re-requesting after a tab is hidden, or when permission
  // state could have changed in another same-origin tab.
  useEffect(()=>{
    const invalidate=()=>{setData(null);setError(false);setLoading(true);setVersion(v=>v+1);};
    const onVisibility=()=>{if(document.visibilityState==='hidden')setData(null);else invalidate();};
    const onStorage=(e:StorageEvent)=>{if(e.key==='secretary_token')invalidate();};
    document.addEventListener('visibilitychange',onVisibility);
    window.addEventListener('storage',onStorage);
    const timer=window.setInterval(()=>{if(document.visibilityState==='visible')invalidate();},120000);
    return ()=>{document.removeEventListener('visibilitychange',onVisibility);window.removeEventListener('storage',onStorage);window.clearInterval(timer);};
  },[]);
  const money=(value:string|null)=>value===null||!data?'—':formatCurrency(lang,Number(value),data.currency);
  const bars=data?.monthly??[];
  const max=Math.max(1,...bars.map(x=>Math.abs(Number(x.sales))));
  return <main className="mx-auto max-w-screen-2xl space-y-4 p-4 sm:p-6">
    <header className="flex flex-wrap items-start justify-between gap-3"><div><h1 className="text-2xl font-semibold text-slate-900">{tl('Business command center','Centro de control')}</h1><p className="text-sm text-slate-600">{tl('Verified QuickBooks reporting','Informes verificados de QuickBooks')}</p></div>
      <div className="flex flex-wrap gap-2"><button className={button} type="button" onClick={()=>{setData(null);setError(false);setLoading(true);setVersion(v=>v+1);}} disabled={loading}>{tl('Refresh','Actualizar')}</button><button className={button} type="button" aria-expanded={customize} onClick={()=>setCustomize(x=>!x)}>{tl('Customize','Personalizar')}</button><Link className="rounded-lg bg-blue-700 px-3 py-2 text-sm font-semibold text-white" to="/insights/report-studio">{tl('Report Studio','Estudio de informes')}</Link></div></header>
    {customize&&<section className={card+' flex flex-wrap gap-4'} aria-label={tl('Dashboard widgets','Paneles')} >{all.map(w=><label key={w} className="inline-flex items-center gap-2 text-sm"><input type="checkbox" checked={widgets.includes(w)} onChange={()=>toggle(w)}/>{{kpis:tl('Sales KPIs','Indicadores'),goals:tl('Goals','Metas'),trend:tl('Trend','Tendencia')}[w]}</label>)}</section>}
    {loading&&<p role="status" className={card}>{tl('Checking permissions and reading verified sales…','Verificando permisos y ventas…')}</p>}
    {error&&<p role="status" className={card}>{tl('Verified sales access or complete data is unavailable. No figures are shown.','Acceso verificado o datos completos no disponibles. No se muestran cifras.')}</p>}
    {data&&<>
      <div className="flex flex-wrap gap-2 text-xs text-slate-600"><span>{tl('Source: QuickBooks Online','Fuente: QuickBooks Online')}</span><span>· {data.scope==='company'?tl('Company scope','Empresa'):tl('Authorized customers only','Solo clientes autorizados')}</span><span>· {data.as_of}</span><span>· {tl('Not GL-reconciled','Sin conciliación contable')}</span></div>
      {widgets.includes('kpis')&&<section className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        {[[tl('YTD net sales','Ventas YTD'),money(data.ytd)],[tl('Quarter to date','Ventas trimestrales'),money(data.qtd)],[tl('Month to date','Ventas mensuales'),money(data.mtd)],[tl('Prior-year YTD','Año anterior YTD'),money(data.prior_ytd)]].map(([label,value])=><Link key={label} to="/insights/report-studio" className={card+' block hover:border-blue-400'}><p className="text-sm text-slate-600">{label}</p><p className="mt-2 text-2xl font-semibold tabular-nums text-slate-900">{value}</p></Link>)}
      </section>}
      {widgets.includes('goals')&&<section className="grid gap-3 sm:grid-cols-2">{(['ytd','qtd'] as const).map(key=>{const goal=data.goals[key];const attainment=goal.attainment_pct===null?null:Number(goal.attainment_pct);return <article key={key} className={card}><h2 className="font-semibold text-slate-900">{key==='ytd'?tl('Annual goal','Meta anual'):tl('Quarterly goal','Meta trimestral')}</h2><p className="mt-1 text-2xl font-semibold text-slate-900">{attainment===null?'—':formatNumber(lang,attainment,{maximumFractionDigits:1})+'%'}</p><div className="mt-2 h-2 overflow-hidden rounded-full bg-slate-100"><div className="h-full rounded-full bg-blue-700" style={{width:Math.max(0,Math.min(100,attainment??0))+'%'}}/></div><dl className="mt-3 grid grid-cols-3 gap-2 text-sm">{[[tl('Target','Meta'),money(goal.target)],[tl('Actual','Real'),money(data[key])],[tl('Remaining','Faltante'),money(goal.remaining)]].map(([label,value])=><div key={label}><dt className="text-xs text-slate-600">{label}</dt><dd className="font-medium tabular-nums">{value}</dd></div>)}</dl>{goal.target===null&&<p className="mt-2 text-xs text-slate-500">{tl('No uniquely confirmed, authorized goal is available.','No hay una meta autorizada y confirmada única.')}</p>}</article>;})}</section>}
      {widgets.includes('trend')&&<section className={card}><h2 className="font-semibold text-slate-900">{tl('Monthly net sales','Ventas netas mensuales')}</h2><div className="mt-3 space-y-2">{bars.map(b=><div key={b.month} className="flex items-center gap-2 text-sm"><span className="w-20 tabular-nums">{b.month}</span><div className="flex-1 rounded bg-slate-100"><div className={Number(b.sales)<0?'h-4 rounded bg-red-600':'h-4 rounded bg-blue-700'} style={{width:Math.abs(Number(b.sales))/max*100+'%'}}/></div><span className="w-28 text-right tabular-nums">{money(b.sales)}</span></div>)}</div></section>}
    </>}
  </main>;
}
