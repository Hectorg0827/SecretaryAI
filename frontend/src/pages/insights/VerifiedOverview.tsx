import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../../lib/api';
import { tl, useT, formatCurrency, formatNumber, formatDate } from '../../lib/i18n';
import { checkedAccess, useReportAccess, type DisplayAccess, type ReportAccess } from './useReportAccess';

type Goal = {target:string|null; remaining:string|null; attainment_pct:string|null; status:string};
type Overview = {
  access: DisplayAccess; as_of_date: string; sales_dimension: string | null;
  ytd:string; qtd:string; mtd:string; prior_ytd:string|null; orders_ytd:number|null;
  monthly:{month:string;sales:string}[]; goals:{ytd:Goal;qtd:Goal};
  currency:string; scope:string; source:string; as_of:string; accounting_reconciled:boolean;
};
type Widget = 'kpis'|'goals'|'trend';
const all: Widget[] = ['kpis','goals','trend'];
const card = 'rounded-xl border border-slate-200 bg-white p-4';
const button = 'rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm';
const layoutKey = (identity:string) => 'lionbi.verified.overview.'+identity;

function layout(identity: string | null) {
  try {
    const raw: unknown = JSON.parse(identity ? localStorage.getItem(layoutKey(identity)) ?? 'null' : 'null');
    const list = Array.isArray(raw) ? [...new Set(raw.filter((x): x is Widget => all.includes(x)))] : [];
    return list.length ? list : all;
  } catch { return all; }
}

function Detail({data, start, end, metric = 'net_sales', children, className}: {
  data: Overview; start: string; end: string; metric?: 'net_sales' | 'prior_sales' | 'orders';
  children: ReactNode; className: string;
}) {
  const group = data.sales_dimension;
  if (!group) return <div className={className}>{children}</div>;
  const definition = { dataset: 'sales', columns: [group, metric], group_by: group, start, end, chart: 'bar' };
  return <Link className={className+' transition-colors hover:bg-blue-50 focus-visible:outline-blue-700'}
    to={'/insights/report-studio?template='+encodeURIComponent(JSON.stringify(definition))}>{children}</Link>;
}

export function VerifiedOverview({identity}:{identity:string|null}) {
  return <OverviewPanel key={identity} identity={identity} />;
}

function OverviewPanel({identity}:{identity:string|null}) {
  const {lang} = useT();
  const [data,setData] = useState<Overview|null>(null);
  const [error,setError] = useState(false);
  const [loading,setLoading] = useState(true);
  const [version,setVersion] = useState(0);
  const [customize,setCustomize] = useState(false);
  const [widgets,setWidgets] = useState<Widget[]>(()=>layout(identity));
  const [sessionChanged,setSessionChanged] = useState(false);
  const token = useRef(localStorage.getItem('secretary_token'));
  const generation = useRef(0);
  const changeLayout = (next: Widget[]) => {
    if (!next.length) return;
    setWidgets(next);
    if (identity) {
      try { localStorage.setItem(layoutKey(identity),JSON.stringify(next)); } catch { /* optional preference */ }
    }
  };
  const refresh = () => {
    generation.current++;
    setData(null); setError(false); setLoading(true); setVersion(v=>v+1);
  };
  useEffect(()=>{
    if (sessionChanged || document.visibilityState === 'hidden') return;
    const ticket = ++generation.current;
    const sent = Date.now();
    let active = true;
    const current = () => active && ticket === generation.current;
    void api.get<Omit<Overview,'access'> & {access:ReportAccess}>('/api/report-studio/overview').then(r=>{
      if (!current()) return;
      if (token.current !== localStorage.getItem('secretary_token')) return setSessionChanged(true);
      setData({...r, access: checkedAccess(r.access, 'sales', sent)});
    }).catch(()=>{if(current()) setError(true);}).finally(()=>{if(current()) setLoading(false);});
    return ()=>{active=false;};
  },[version,sessionChanged]);
  useReportAccess(data?.access, () => {setData(null); setError(true);});
  useEffect(()=>{
    const onVisibility = () => {
      if (document.visibilityState === 'hidden') {generation.current++; setData(null);}
      else refresh();
    };
    const onStorage = (e:StorageEvent) => {
      if (e.key === null || e.key === 'secretary_token') {
        generation.current++; setData(null); setSessionChanged(true);
      }
    };
    document.addEventListener('visibilitychange',onVisibility);
    window.addEventListener('storage',onStorage);
    const timer = window.setInterval(()=>{if(document.visibilityState==='visible') refresh();},120000);
    return ()=>{
      document.removeEventListener('visibilitychange',onVisibility);
      window.removeEventListener('storage',onStorage);
      window.clearInterval(timer);
    };
  },[]);
  if (sessionChanged || token.current !== localStorage.getItem('secretary_token')) {
    return <main className="p-6"><p role="status">{tl('Your session changed. Reload to verify access.','Tu sesión cambió. Vuelve a cargar para verificar el acceso.')}</p>
      <button type="button" className={button} onClick={()=>window.location.reload()}>{tl('Reload','Volver a cargar')}</button>
    </main>;
  }
  const labels = {kpis:tl('Sales KPIs','Indicadores'), goals:tl('Goals','Metas'), trend:tl('Trend','Tendencia')};
  return <main className="mx-auto max-w-screen-2xl space-y-4 p-4 sm:p-6">
    <header className="flex flex-wrap items-start justify-between gap-3">
      <div><h1 className="text-2xl font-semibold text-slate-900">{tl('Business command center','Centro de control')}</h1>
        {data && <p className="text-sm text-slate-600">QuickBooks Online · {data.scope==='company'?tl('Company','Empresa'):tl('Authorized customers only','Solo clientes autorizados')} · {data.currency} · {formatDate(lang,data.as_of,{dateStyle:'medium',timeStyle:'short'})}</p>}
      </div>
      <div className="flex flex-wrap gap-2">
        <button className={button} type="button" onClick={refresh} disabled={loading}>{tl('Refresh','Actualizar')}</button>
        <button className={button} type="button" aria-expanded={customize} onClick={()=>setCustomize(x=>!x)}>{tl('Customize','Personalizar')}</button>
        <Link className="rounded-lg bg-blue-700 px-3 py-2 text-sm font-semibold text-white" to="/insights/report-studio">{tl('Report Studio','Estudio de informes')}</Link>
      </div>
    </header>
    {customize && <section className={card+' flex flex-wrap items-center gap-4'} aria-label={tl('Dashboard widgets','Paneles')}>
      {[...widgets,...all.filter(w=>!widgets.includes(w))].map((w,i)=><div key={w} className="flex items-center gap-2 text-sm">
        <label className="inline-flex items-center gap-2"><input type="checkbox" checked={widgets.includes(w)}
          disabled={widgets.length===1 && widgets.includes(w)}
          onChange={e=>changeLayout(e.target.checked?[...widgets,w]:widgets.filter(x=>x!==w))}/>{labels[w]}</label>
        {i>0 && widgets.includes(w) && <button type="button" className="rounded border px-2 py-1"
          aria-label={tl('Move up ','Subir ')+labels[w]} onClick={()=>{
            const next = [...widgets];
            [next[i-1],next[i]] = [next[i],next[i-1]];
            changeLayout(next);
          }}>↑</button>}
      </div>)}
      <button type="button" className="text-sm text-blue-700" onClick={()=>changeLayout(all)}>{tl('Reset layout','Restablecer paneles')}</button>
    </section>}
    {loading && <p role="status" className={card}>{tl('Checking access and reading sales…','Verificando acceso y ventas…')}</p>}
    {error && <p role="status" className={card}>{tl('Sales or access could not be verified. Refresh to try again.','No se pudieron verificar las ventas o el acceso. Vuelve a actualizar.')}</p>}
    {data && <Figures data={data} widgets={widgets}/>}
  </main>;
}

function Figures({data, widgets}: {data:Overview; widgets:Widget[]}) {
  const {lang} = useT();
  const money = (value:string|null)=>value===null?'—':formatCurrency(lang,Number(value),data.currency);
  const end = data.as_of_date;
  const month = Number(end.slice(5,7));
  const quarter = Math.ceil(month/3);
  const ytd = end.slice(0,4)+'-01-01';
  const qtd = end.slice(0,5)+String(quarter*3-2).padStart(2,'0')+'-01';
  const mtd = end.slice(0,7)+'-01';
  const max = Math.max(1,...data.monthly.map(x=>Math.abs(Number(x.sales))));
  const measures = [
    {label:tl('YTD net sales','Ventas YTD'),value:money(data.ytd),start:ytd,metric:'net_sales'},
    {label:tl('Quarter to date','Ventas trimestrales'),value:money(data.qtd),start:qtd,metric:'net_sales'},
    {label:tl('Month to date','Ventas mensuales'),value:money(data.mtd),start:mtd,metric:'net_sales'},
    ...(data.prior_ytd!==null ? [{label:tl('Prior-year YTD','Año anterior YTD'),value:money(data.prior_ytd),start:ytd,metric:'prior_sales'}] : []),
    ...(data.orders_ytd!==null ? [{label:tl('Orders YTD','Pedidos YTD'),value:formatNumber(lang,data.orders_ytd),start:ytd,metric:'orders'}] : []),
  ] as {label:string;value:string;start:string;metric:'net_sales'|'prior_sales'|'orders'}[];
  const panels = {
    kpis: <section key="kpis" aria-label={tl('Sales totals','Totales de ventas')} className="grid gap-3 sm:grid-cols-[repeat(auto-fit,minmax(175px,1fr))]">
      {measures.map(m=><Detail key={m.label} data={data} start={m.start} end={end} metric={m.metric} className={card+' block min-w-0'}>
        <p className="flex justify-between text-sm text-slate-600">{m.label}{data.sales_dimension && <span aria-hidden="true">↗</span>}</p>
        <p className="mt-2 break-words text-xl font-semibold tabular-nums text-slate-900">{m.value}</p>
      </Detail>)}
    </section>,
    goals: <section key="goals" aria-label={tl('Goals','Metas')} className="grid gap-3 lg:grid-cols-2">
      {(['ytd','qtd'] as const).map(key=>{
        const goal = data.goals[key];
        const pct = goal.attainment_pct===null ? null : Number(goal.attainment_pct);
        const title = key==='ytd' ? tl('Annual goal','Meta anual') : tl('Quarterly goal','Meta trimestral')+' · Q'+quarter;
        return <article key={key} className={card}>
          <div className="flex items-center justify-between gap-2">
            <h2 className="font-semibold text-slate-900">{title}</h2>
            {pct!==null && <span className="text-lg font-semibold tabular-nums">{formatNumber(lang,pct,{maximumFractionDigits:1})}%</span>}
          </div>
          {pct!==null && <div className="mt-3 h-2 overflow-hidden rounded-full bg-slate-100">
            <div className={pct>=100?'h-full rounded-full bg-emerald-600':'h-full rounded-full bg-blue-700'}
              style={{width:Math.max(0,Math.min(100,pct))+'%'}}/>
          </div>}
          <dl className="mt-4 grid gap-2 text-sm sm:grid-cols-3">
            <div><dt className="text-xs text-slate-600">{tl('Target','Meta')}</dt><dd className="font-medium tabular-nums">{money(goal.target)}</dd></div>
            <div><dt className="text-xs text-slate-600">{tl('Actual','Real')}</dt><dd>
              <Detail data={data} start={key==='ytd'?ytd:qtd} end={end}
                className={'inline-block font-medium tabular-nums'+(data.sales_dimension?' text-blue-700 underline':'')}>{money(data[key])}</Detail>
            </dd></div>
            <div><dt className="text-xs text-slate-600">{tl('Remaining','Faltante')}</dt><dd className="font-medium tabular-nums">{money(goal.remaining)}</dd></div>
          </dl>
          {goal.target===null && <p className="mt-2 text-xs text-slate-500">{tl('No confirmed target available for this view.','No hay una meta confirmada para esta vista.')}</p>}
        </article>;
      })}
    </section>,
    trend: <section key="trend" aria-label={tl('Monthly net sales','Ventas netas mensuales')} className={card}>
      <h2 className="mb-3 font-semibold text-slate-900">{tl('Monthly net sales','Ventas netas mensuales')}</h2>
      {data.monthly.map(b=>{
        const start = b.month+'-01';
        const last = new Date(Date.UTC(Number(b.month.slice(0,4)),Number(b.month.slice(5)),0)).toISOString().slice(0,10);
        return <Detail key={b.month} data={data} start={start} end={last<end?last:end} className="flex items-center gap-3 rounded-md py-1.5 text-sm">
          <span className="w-12">{formatDate(lang,start,{month:'short'})}</span>
          <div className="flex-1 rounded bg-slate-100"><div className={Number(b.sales)<0?'h-3 rounded bg-red-600':'h-3 rounded bg-blue-700'}
            style={{width:Math.abs(Number(b.sales))/max*100+'%'}}/></div>
          <span className="min-w-28 text-right tabular-nums">{money(b.sales)}</span>
        </Detail>;
      })}
    </section>,
  };
  return <>
    {widgets.map(key=>panels[key])}
    <p className="text-xs text-slate-500">{tl('Through','Hasta')} {formatDate(lang,end)} · {tl('Not reconciled to the general ledger','Sin conciliar con el libro mayor')}</p>
  </>;
}
