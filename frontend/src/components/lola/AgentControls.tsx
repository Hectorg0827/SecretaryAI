import { useEffect, useState } from 'react';
import { api } from '../../lib/api';
import { useT } from '../../lib/i18n';

type Prefs = { detail: string; compare: string; unit: string; tone: string; cadence_hours: number };
const defaults: Prefs = { detail: 'brief', compare: 'year', unit: 'both', tone: 'friendly', cadence_hours: 24 };
const prefPath = '/api/leadership/my-preferences';
const control = 'rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900';

export function PersonalDefaults({ onCadence }: { onCadence: (hours: number) => void }) {
  const { lang } = useT();
  const t = (a: string,b: string) => lang === 'es' ? b : a;
  const [current, set] = useState(defaults);
  const [busy, setBusy] = useState(true);
  const [message, tell] = useState('');
  useEffect(() => {
    let live = true;
    api.get<Prefs | null>(prefPath).then(p => {
      if (live && p?.cadence_hours) { set(p); onCadence(p.cadence_hours); }
    }).catch(() => { if (live) tell(lang === 'es' ? 'No disponible' : 'Unavailable'); })
      .finally(() => { if (live) setBusy(false); });
    return () => { live = false; };
  }, [onCadence, lang]);
  async function persist(clear: boolean) {
    setBusy(true);
    try {
      if (clear) await api.delete(prefPath);
      else await api.put(prefPath, current);
      const saved = clear ? defaults : current;
      set(saved); onCadence(saved.cadence_hours);
      tell(clear ? t('Cleared', 'Eliminado') : t('Saved', 'Guardado'));
    } catch { tell(t('Change unconfirmed','Cambio sin confirmar')); }
    finally { setBusy(false); }
  }
  const fields: [keyof Prefs, string, Record<string,string>][] = [
    ['detail',t('Answers','Respuestas'),{ brief:t('Brief','Breves'),detailed:t('Detailed','Detalladas') }],
    ['compare',t('Compare with','Comparar con'),{year:t('Last year','Año anterior'),period:t('Prior period','Período anterior'),goal:t('Target','Meta')}],
    ['unit',t('Sales','Ventas'),{both:t('Dollars and cases','Dólares y cajas'),cases:t('Cases','Cajas'),dollars:t('Dollars','Dólares')}],
    ['tone',t('Tone','Tono'),{friendly:t('Friendly','Amable'),formal:'Formal',direct:t('Direct','Directo')}],
    ['cadence_hours',t('New assignments','Nuevas asignaciones'),{'6':'6 h','24':'24 h','168':t('Weekly','Semanal')}],
  ];
  return <details className="my-3 text-sm">
    <summary className="cursor-pointer font-medium">{t('My Lola preferences','Mis preferencias de Lola')}</summary>
    <fieldset disabled={busy} className="my-2 flex flex-wrap items-end gap-3">
      {fields.map(([key, label, choices]) => <label key={key} className="grid gap-1">{label}
        <select value={current[key]} className={control} onChange={e => {
          tell(''); set({...current, [key]: key === 'cadence_hours' ? Number(e.target.value) : e.target.value});
        }}>{Object.entries(choices).map(([value, name]) => <option key={value} value={value}>{name}</option>)}</select>
      </label>)}
      <button className={control} onClick={() => void persist(false)}>{t('Save for me','Guardar para mí')}</button>
      <button className={control} onClick={() => void persist(true)}>{t('Forget my preferences','Olvidar mis preferencias')}</button>
      <span role="status">{message}</span>
    </fieldset>
  </details>;
}

type Step = { specialist: string; threshold: number; when: string; after?: number };
type Evidence = { unknown?: number; specialist: string; status: string; count?: number; change?: number; examples?: string[]; at?: string };
export type Context = { plan?: { steps: Step[] }; results?: Evidence[] };
export type Findings = { evidence?: Evidence[]; match?: { method: string; amount: string; supplier: string; reference: string;
  claim_number: string; received_on: string; quickbooks_id: string } };

export function PlanReview({ context, finding, approve, busy }: {
  context?: Context; finding: Findings; approve?: () => void; busy: boolean;
}) {
  const { lang } = useT();
  const t = (a: string,b: string) => lang === 'es' ? b : a;
  const labels: Record<string,string> = {
    sales: t('Customers invoiced in the prior 30 days but absent in the latest 30 complete days','Clientes facturados en los 30 días anteriores y ausentes en los últimos 30 días completos'),
    inventory: t('Products with low or critical stock','Productos con existencias bajas o críticas'),
    collections: t('Overdue invoices','Facturas vencidas'), claims: t('Late supplier claims','Reclamaciones vencidas'),
    goals: t('Sales goals behind or blocked','Metas de ventas atrasadas o bloqueadas'),
    risk: t('Threshold reached','Umbral alcanzado'), clear:t('Below threshold','Por debajo del umbral'),
    partial: t('Incomplete data','Datos parciales'),
    skipped:t('Condition not met','Condición no cumplida'), unavailable:t('Unavailable','No disponible'),
    blocked:t('Waiting for data','En espera de datos'), always:t('After completion','Al completar'),
    credit:t('Credit','Crédito'),check:t('Check','Cheque'),
  };
  const [reviewing, review] = useState(false);
  const m = finding.match;
  const evidence = context?.results || finding.evidence;
  return <>
    {context?.plan && <div className="my-3 rounded-lg bg-slate-50 p-3 text-sm">
      <strong>{t('Company-wide investigation','Investigación de toda la empresa')}</strong>
      <ol className="list-decimal space-y-2 pl-5">{context.plan.steps.map((step,i) => {
        const result = evidence?.[i];
        return <li key={step.specialist}>{labels[step.specialist]} ≥ {step.threshold}
          {step.after && <span> · {t('Step','Paso')} {step.after} · {labels[step.when]}</span>}
          {result && <div className="break-words font-medium">{labels[result.status]} {result.count}
            {!!result.unknown && <span> · {result.unknown} {t('not assessed','sin evaluar')}</span>}
            {result.change != null && <span> ({result.change > 0 ? '+' : ''}{result.change} {t('since last check','desde la última revisión')})</span>}
            {' '}{result.examples?.join(' · ')}</div>}
        </li>;
      })}</ol>
    </div>}
    {approve && m && <div className="my-3 rounded-lg border border-amber-300 p-3 text-sm">
      <strong>{m.supplier} · {m.claim_number}</strong>
      <p>{labels[m.method]} {m.reference} · {m.received_on} · {m.amount} · QB {m.quickbooks_id}</p>
      <p>{t('Records this existing settlement in Lion BI only. No transfer or QuickBooks write.',
        'Registra el pago existente solo en Lion BI. Sin transferencias ni cambios en QuickBooks.')}</p>
      {!reviewing ? <button className={control} disabled={busy} onClick={() => review(true)}>
        {t('Review settlement','Revisar pago')}</button> : <div className="flex flex-wrap gap-2">
        <button className={control} disabled={busy} onClick={() => review(false)}>{t('Cancel','Cancelar')}</button>
        <button className={control} disabled={busy} onClick={() => { review(false); approve(); }}>
          {t('Approve and record settlement','Aprobar y registrar pago')} · {m.amount}
        </button>
      </div>}
    </div>}
  </>;
}
