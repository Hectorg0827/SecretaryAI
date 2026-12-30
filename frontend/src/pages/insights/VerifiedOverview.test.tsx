// @vitest-environment happy-dom
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { ReportStudio } from './ReportStudio';
import { VerifiedOverview } from './VerifiedOverview';

const api = vi.hoisted(() => ({get:vi.fn(), post:vi.fn()}));
vi.mock('../../lib/api',()=>({api}));
const access = {dataset:'sales',revision:'a'.repeat(64),ttl_ms:40000};
const goal = {target:'1000.00', remaining:'400.00', attainment_pct:'60.0',status:'confirmed'};
const overview = {
  access, as_of_date:'2024-04-16', as_of:'2024-04-16T17:00:00Z', scope:'company', currency:'USD',
  sales_dimension:'customer', ytd:'600.00', qtd:'100.00', mtd:'100.00', prior_ytd:'520.00', orders_ytd:8,
  goals:{ytd:goal,qtd:{...goal,target:'200.00',remaining:'100.00',attainment_pct:'50.0'}},
  monthly:[{month:'2024-01',sales:'200.00'},{month:'2024-02',sales:'200.00'},
           {month:'2024-03',sales:'100.00'},{month:'2024-04',sales:'100.00'}],
};
let host: HTMLDivElement;
let root: Root;
beforeEach(()=>{
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  localStorage.setItem('secretary_token','fixture');
  host=document.createElement('div');
  document.body.appendChild(host);
  root=createRoot(host);
  api.get.mockResolvedValue(overview);
  api.post.mockResolvedValue(access);
});
afterEach(()=>{
  act(()=>root.unmount());
  host.remove();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.resetAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
});
async function render(identity='company/user'){
  await act(async()=>{root.render(<MemoryRouter><VerifiedOverview identity={identity}/></MemoryRouter>);});
}
async function tick(ms: number) {
  await act(async()=>{await vi.advanceTimersByTimeAsync(ms);});
}
function drill(label: string){
  const a=Array.from(host.querySelectorAll('a')).find(a=>a.textContent?.includes(label))!;
  return JSON.parse(new URL(a.href).searchParams.get('template')!);
}

it('matches the source date, authorized dimension and period for each detail link',async()=>{
  await render();
  expect(drill('YTD net sales')).toEqual({dataset:'sales',group_by:'customer',columns:['customer','net_sales'],
    start:'2024-01-01',end:'2024-04-16',chart:'bar'});
  expect(drill('Quarter to date')).toMatchObject({start:'2024-04-01',end:'2024-04-16'});
  expect(drill('Month to date')).toMatchObject({start:'2024-04-01'});
  expect(drill('Prior-year YTD')).toMatchObject({columns:['customer','prior_sales'],start:'2024-01-01'});
  expect(drill('Orders YTD').columns).toEqual(['customer','orders']);
  expect(drill('Feb')).toMatchObject({start:'2024-02-01',end:'2024-02-29'});
  expect(drill('Apr').end).toBe('2024-04-16');
  expect(host.querySelector('article')?.textContent).toContain('$400.00');
  expect(host.querySelectorAll('article')[1].textContent).toContain('50%');
  expect(host.querySelectorAll('article a')).toHaveLength(2);
  expect(api.post).not.toHaveBeenCalled();
});

it('omits restricted measures and detail links for a summary grant',async()=>{
  api.get.mockResolvedValue({...overview,sales_dimension:null,prior_ytd:null,orders_ytd:null});
  await render();
  expect(host.textContent).toContain('$600.00');
  expect(host.textContent).not.toContain('Prior-year');
  expect(host.textContent).not.toContain('Orders YTD');
  expect(host.querySelectorAll('a[href*="template"]')).toHaveLength(0);
});

it('keeps layout by user without storing any financial records',async()=>{
  await render();
  const button=(name:string)=>Array.from(host.querySelectorAll('button')).find(b=>b.textContent===name)!;
  await act(async()=>{button('Customize').click();});
  await act(async()=>{host.querySelector<HTMLButtonElement>('[aria-label="Move up Goals"]')!.click();});
  expect(localStorage.getItem('lionbi.verified.overview.company/user')).toBe('["goals","kpis","trend"]');
  await render('company/other');
  expect(host.querySelector('section')?.getAttribute('aria-label')).toBe('Sales totals');
  await render();
  expect(host.querySelector('section')?.getAttribute('aria-label')).toBe('Goals');
  await act(async()=>{button('Customize').click();});
  await act(async()=>{button('Reset layout').click();});
  expect(localStorage.getItem('lionbi.verified.overview.company/user')).toBe('["kpis","goals","trend"]');
});

it('rechecks without reading sales again and clears data on a narrower grant',async()=>{
  vi.useFakeTimers();
  await render();
  await tick(30000);
  expect(api.post).toHaveBeenCalledWith('/api/report-studio/access-status',{dataset:'sales'});
  expect(api.get).toHaveBeenCalledTimes(1);
  expect(host.textContent).toContain('$600.00');
  api.post.mockResolvedValue({...access,revision:'b'.repeat(64)});
  await tick(30000);
  expect(host.textContent).not.toContain('$600.00');
  expect(host.querySelector('article')).toBeNull();
  expect(host.textContent).toContain('could not be verified');
});

it('never keeps results beyond expiry when a renewal hangs or finishes late',async()=>{
  vi.useFakeTimers();
  let release!: (result: unknown)=>void;
  api.post.mockReturnValue(new Promise(done=>{release=done;}));
  await render();
  await tick(40001);
  expect(host.textContent).not.toContain('$600.00');
  await act(async()=>{release(access);});
  expect(host.textContent).not.toContain('$600.00');
});

it('clears figures on early expiry without extending a short grant',async()=>{
  vi.useFakeTimers();
  api.get.mockResolvedValue({...overview,access:{...access,ttl_ms:3000}});
  await render();
  expect(host.textContent).toContain('$600.00');
  await tick(3001);
  expect(host.textContent).not.toContain('$600.00');
  expect(api.post).not.toHaveBeenCalled();
});

it('does not redisplay a late response while the tab is hidden',async()=>{
  let release!: (payload: unknown)=>void;
  api.get.mockReturnValueOnce(new Promise(done=>{release=done;}));
  await render();
  const visibility = vi.spyOn(document,'visibilityState','get').mockReturnValue('hidden');
  await act(async()=>{document.dispatchEvent(new Event('visibilitychange')); release(overview);});
  expect(host.textContent).not.toContain('$600.00');
  visibility.mockReturnValue('visible');
  await act(async()=>{document.dispatchEvent(new Event('visibilitychange'));});
  expect(host.textContent).toContain('$600.00');
  expect(api.get).toHaveBeenCalledTimes(2);
});

it('requires a reload after another account replaces the session',async()=>{
  await render();
  await act(async()=>{
    localStorage.setItem('secretary_token','other');
    window.dispatchEvent(new StorageEvent('storage',{key:'secretary_token'}));
  });
  expect(host.textContent).not.toContain('$600.00');
  expect(host.textContent).toContain('Your session changed');
  expect(api.get).toHaveBeenCalledTimes(1);
});

it('opens the exact clicked month in Report Studio and asks for a fresh preview',async()=>{
  api.get.mockResolvedValueOnce(overview)
    .mockResolvedValueOnce({datasets:[{dataset:'sales',fields:['customer','net_sales'],scope:'customers'}]})
    .mockResolvedValueOnce({reports:[]});
  await act(async()=>{
    root.render(<MemoryRouter initialEntries={['/insights/secure-overview']}><Routes>
      <Route path="/insights/secure-overview" element={<VerifiedOverview identity="company/user"/>}/>
      <Route path="/insights/report-studio" element={<ReportStudio/>}/>
    </Routes></MemoryRouter>);
  });
  const feb = Array.from(host.querySelectorAll('a')).find(a=>a.textContent?.includes('Feb'))!;
  await act(async()=>{feb.click();});
  expect(host.textContent).toContain('Build your report');
  expect(host.textContent).not.toContain('$600.00');
  expect(api.post).not.toHaveBeenCalled();
  api.post.mockResolvedValueOnce({columns:['customer','net_sales'],rows:[['Newly checked','20.00']],access});
  await act(async()=>{Array.from(host.querySelectorAll('button')).find(b=>b.textContent==='Run report')!.click();});
  expect(api.post).toHaveBeenCalledWith('/api/report-studio/preview',{
    dataset:'sales',columns:['customer','net_sales'],group_by:'customer',chart:'bar',start:'2024-02-01',end:'2024-02-29'
  });
  expect(host.textContent).toContain('Newly checked');
});
