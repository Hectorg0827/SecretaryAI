import { PersonalDefaults, PlanReview, type Context, type Findings } from './AgentControls';
import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../../lib/api';
import { useT } from '../../lib/i18n';

type Source = { source_id: string; title: string; due_on?: string };
type Finding = Findings & { starts?: string; promised_on?: string; step?: string; code?: string; attention?: boolean; actual?: string; target?: string; unit?: string; deadline?: string; blockers?: number };
type Watch = Source & {
  source_context?: Context;
  id: string; mode: string; note: string; kind: string; state: string; revision: number; cadence_hours: number;
  checked_at?: string; next_check?: string; finding: Finding;
  history: (Finding & { at: string; action: string })[];
};
const path = '/api/leadership/assignments';
const input = 'rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 max-w-full';
const button = 'rounded-lg border border-slate-300 px-3 py-1.5 text-sm font-medium disabled:opacity-50';

export function LolaAssignments() {
  const { lang } = useT();
  const t = (en: string, es: string) => lang === 'es' ? es : en;
  const [hours, setHours] = useState(24);
  const [items, setItems] = useState<Watch[]>([]);
  const [kind, setKind] = useState('');
  const [sources, setSources] = useState<Source[]>([]);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [archive, setArchive] = useState(false);
  const labels: Record<string, string> = {
    restock: t('Review stock coverage and open purchase orders.', 'Revise existencias y órdenes de compra pendientes.'),
    review_goals: t('Review goal progress and unresolved blockers.', 'Revise el progreso y los obstáculos pendientes.'),
    investigation: t('Investigation','Investigación'), exceptions: t('Threshold reached','Umbral alcanzado'),
    below_threshold: t('Below thresholds','Por debajo de los umbrales'), delegated: t('Step checked','Paso revisado'),
    settled: t('Settlement approved','Pago aprobado'), approval: t('Approval needed','Requiere aprobación'),
    verify_match: t('Verify the supplier and document before approval.','Verifique el proveedor y el documento antes de aprobar.'),
    proposed: t('Awaiting confirmation', 'Pendiente de confirmación'), confirm: t('Start monitoring', 'Iniciar seguimiento'),
    changed: t('Source updated', 'Registro actualizado'),
    observe: t('Monitor only','Solo vigilar'), recommend: t('Suggest next step','Sugerir próximo paso'),
    draft: t('Prepare follow-up','Preparar seguimiento'),
    retry: t('Check the connection. Lola will retry.', 'Revise la conexión. Lola volverá a intentarlo.'),
    inspect: t('Verify the original record before following up.', 'Verifique el registro original antes de continuar.'),
    done: t('Monitoring complete.', 'Seguimiento completado.'),
    blockers: t('Resolve the open blockers on this goal.', 'Resuelva los obstáculos pendientes de la meta.'),
    recover: t('Review declining customers with the sales team.', 'Revise los clientes en descenso con el equipo de ventas.'),
    collect: t('Reconcile unapplied credits before contacting the customer.', 'Revise los créditos sin aplicar antes de contactar al cliente.'),
    supplier: t('Check supplier credits and confirm the claim reference.', 'Revise los créditos del proveedor y confirme la referencia.'),
    monitor: t('Continue monitoring.', 'Continuar el seguimiento.'),
    goal: t('Sales target', 'Meta de ventas'), invoice: t('Invoice balance', 'Saldo de factura'),
    claim: t('Supplier claim', 'Reclamación al proveedor'), active: t('Watching', 'En seguimiento'),
    paused: t('Paused', 'En pausa'), closed: t('Closed manually', 'Cierre manual'),
    verified: t('Verified', 'Verificado'), created: t('Created', 'Creada'),
    pause: t('Pause', 'Pausar'), resume: t('Resume', 'Reanudar'), close: t('Close', 'Cerrar'),
    check: t('Queue check', 'Solicitar revisión'), waiting: t('Pending', 'Pendiente'),
    scheduled: t('Scheduled','Programada'), partial: t('Incomplete data','Datos parciales'),
    overdue: t('Past due', 'Vencido'), review: t('Check source', 'Revisar fuente'),
    unavailable: t('Source unavailable', 'Fuente no disponible'), achieved: t('Target reached', 'Meta alcanzada'),
    reimbursed: t('Full settlement recorded', 'Liquidación completa registrada'),
    zero_balance: t('Zero balance · verify payment method', 'Saldo cero · verificar forma de pago'),
    behind: t('Behind pace', 'Por debajo del ritmo previsto'), missed: t('Target missed', 'Meta incumplida'),
    on_track: t('On track', 'Al ritmo previsto'), in_progress: t('In progress', 'En curso'),
  };
  const drafts: Record<string, string> = {
    collect: t('Could you confirm the payment date for this invoice or share the remittance details if already sent?',
      '¿Podría confirmar la fecha de pago de esta factura o compartir el comprobante si ya realizó el pago?'),
    supplier: t('Could you confirm the status of this claim and the expected settlement date?',
      '¿Podría confirmar el estado de esta reclamación y la fecha prevista de liquidación?'),
    recover: t('Please identify the accounts behind the sales gap and send a recovery plan with owners and dates.',
      'Identifiquen las cuentas que explican la diferencia de ventas y envíen un plan con responsables y fechas.'),
    blockers: t('Please confirm who owns each open issue and when we can expect it to be resolved.',
      'Confirmen quién está a cargo de cada asunto pendiente y cuándo se resolverá.'),
  };
  useEffect(() => {
    let alive = true;
    const load = async () => {
      try {
        const data = await api.get<Watch[]>(path);
        if (!Array.isArray(data)) throw Error();
        if (alive) setItems(data);
      } catch { if (alive) { setItems([]); setError(true); } }
    };
    void load();
    const timer = window.setInterval(() => { if (!document.hidden) void load(); }, 120000);
    return () => { alive = false; window.clearInterval(timer); };
  }, [refresh]);
  useEffect(() => {
    if (!kind) return;
    let alive = true;
    setLoading(true);
    api.get<Source[]>(`/api/leadership/assignment-sources/${kind}`)
      .then(data => { if (alive && Array.isArray(data)) setSources(data); })
      .catch(() => { if (alive) setError(true); })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [kind]);

  async function save(work: () => Promise<unknown>) {
    setBusy(true); setError(false);
    try { await work(); setKind(''); setSources([]); }
    catch { setError(true); }
    finally { setBusy(false); setRefresh(n => n + 1); }
  }
  const time = (value: string) => new Date(value).toLocaleString(lang === 'es' ? 'es-US' : 'en-US',
    { timeZone: 'UTC', year: 'numeric', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
  const status = (f: Finding) => [
    f.code && labels[f.code], f.actual != null && [f.actual, f.target && '/ ' + f.target, f.unit].filter(Boolean).join(' '),
    f.starts, f.promised_on ? t('Promised ', 'Promesa ') + f.promised_on : f.deadline, f.blockers ? t('Blockers ', 'Bloqueos ') + f.blockers : '',
  ].filter(Boolean).join(' · ');
  const open = items.filter(r => ['proposed', 'active', 'paused'].includes(r.state));
  const urgent = (r: Watch) => r.state === 'proposed' || r.state === 'active' && (r.finding.attention ||
    (r.next_check && Date.parse(r.next_check) < Date.now() - 1800000));
  const visible = archive ? items.filter(r => !open.includes(r)) : open.slice().sort((a,b) => Number(!!urgent(b)) - Number(!!urgent(a)));
  const free = sources.filter(s => !open.some(r => r.kind === kind && r.source_id === s.source_id));
  return <section className="mb-6 rounded-2xl border border-slate-200 bg-white p-5 text-slate-900">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h2 className="text-lg font-semibold">{t('Lola assignments', 'Asignaciones de Lola')} · {open.length}</h2>
      <button className={button} onClick={() => setArchive(!archive)}>{archive ? t('Current', 'Actuales') : t('History', 'Historial')}</button>
    </div>
    <p className="my-2 text-sm text-slate-600">{t('Owners and managers share these checks. Recording a supplier settlement in Lion BI requires approval. Times are UTC.',
      'Seguimiento compartido entre dueños y gerentes. Registrar un pago de proveedor en Lion BI requiere aprobación. Horario UTC.')}</p>
    {error && <p role="alert">{t('Could not complete request. Check the connection or refresh.', 'No se pudo completar la solicitud. Revise la conexión o actualice.')}
      <button className={button} onClick={() => { setError(false); setRefresh(n => n + 1); setKind(''); setSources([]); }}>{t('Refresh','Actualizar')}</button></p>}
    <PersonalDefaults onCadence={setHours} />
    {!archive && <form className="my-3 flex flex-wrap items-end gap-2" onSubmit={e => {
      e.preventDefault();
      const data = new FormData(e.currentTarget);
      void save(() => api.post(path, { kind, note: data.get('note'), mode: data.get('mode'), source_id: data.get('source'), cadence_hours: Number(data.get('hours')), due_on: data.get('due') || null }));
    }}>
      <select aria-label={t('Monitor', 'Seguimiento')} className={input} value={kind} disabled={busy}
        onChange={e => { setSources([]); setKind(e.target.value); }}>
        <option value="">{t('+ Monitor a record', '+ Vigilar un registro')}</option>
        {['goal','invoice','claim'].map(k => <option key={k} value={k}>{labels[k]}</option>)}
      </select>
      {kind && (loading ? '…' : free.length === 0 ? <span>{t('No eligible records', 'Sin registros disponibles')}</span> : <>
        <select required name="source" aria-label={t('Record','Registro')} className={input} defaultValue="">
          <option value="">{t('Choose record', 'Elegir registro')}</option>
          {free.map(s => <option key={s.source_id} value={s.source_id}>{s.title} {s.due_on}</option>)}
        </select>
        {kind === 'invoice' && <label className="text-sm">{t('Promised date (optional)', 'Fecha prometida (opcional)')} <input className={input} name="due" type="date"/></label>}
        <select name="hours" aria-label={t('Frequency','Frecuencia')} className={input} key={hours} defaultValue={hours}>
          <option value="6">{t('Every 6 hours', 'Cada 6 horas')}</option><option value="24">{t('Daily','Diario')}</option><option value="168">{t('Weekly','Semanal')}</option>
        </select>
        <select name="mode" aria-label={t('Authority','Autonomía')} className={input} defaultValue="recommend">
          {['observe','recommend','draft'].map(m => <option key={m} value={m}>{labels[m]}</option>)}
        </select>
        <input name="note" className={input} maxLength={400} placeholder={t('Shared note (optional)', 'Nota compartida (opcional)')} aria-label={t('Shared note','Nota compartida')} />
        <button disabled={busy} className="rounded-lg bg-slate-900 px-4 py-2 text-sm text-white">{t('Start monitoring', 'Iniciar seguimiento')}</button>
      </>)}
    </form>}
    {archive && visible.length === 500 && <p>{t('Showing the 500 most recent archived assignments.', 'Se muestran las 500 asignaciones archivadas más recientes.')}</p>}
    {visible.map(r => <details key={r.id} className="border-t border-slate-200 py-3">
      <summary className="cursor-pointer break-words">
        <strong>{r.title}</strong> · {labels[r.state]}
        <span className={urgent(r) ? 'block text-sm text-amber-800' : 'block text-sm text-slate-600'}>
          {urgent(r) && t('Needs review · ', 'Requiere revisión · ')}{status(r.finding)}
          {r.checked_at && ' · ' + time(r.checked_at)}
          {r.next_check && ' · ' + t('Next ', 'Próxima ') + time(r.next_check)}
        </span>
      </summary>
      {r.state === 'proposed' && <p className="my-2 text-sm">
        {t('Confirm this record and schedule to start.', 'Confirme el registro y la frecuencia para iniciar.')} {labels[r.mode]} · {r.cadence_hours} h · {r.due_on}
      </p>}
      <PlanReview key={r.revision} context={r.source_context} finding={r.finding} busy={busy}
        approve={r.state === 'active' && r.kind === 'claim' && r.mode === 'draft' ? () =>
          void save(() => api.post(`${path}/${r.id}/settle`, { revision: r.revision, confirm: 'record_matched_settlement' })) : undefined}/>
      {r.note && <p className="my-2 break-words text-sm">{t('Team note','Nota del equipo')} · {r.note}</p>}
      {r.state === 'active' && r.finding.step && <>
        <p className="my-2 text-sm">{labels[r.finding.step]}</p>
        {r.mode === 'draft' && drafts[r.finding.step] && <label className="text-sm">
          {t('Draft for review · verify current figures before use','Borrador para revisión · verifique las cifras antes de usarlo')}
          <textarea key={r.revision} className={input + ' w-full'} readOnly rows={3} value={r.title + '\n' + drafts[r.finding.step]}/>
        </label>}
      </>}
      <div className="my-3 flex flex-wrap items-center gap-2">
        <Link className="underline" to={r.kind === 'claim' ? '/bill-backs' : r.kind === 'invoice' ? '/finance' : '/insights'}>
          {labels[r.kind]} · {r.cadence_hours} h</Link>
        {(r.state === 'proposed' ? ['confirm','close'] : r.state === 'active' ? ['check','pause','close'] : r.state === 'paused' ? ['resume','close'] : []).map(action =>
          <button className={button} disabled={busy} key={action} onClick={() => {
            if (action === 'close' && !window.confirm(t('Stop monitoring without verifying the outcome?', '¿Cerrar sin verificar el resultado?'))) return;
            void save(() => api.patch(`${path}/${r.id}`, { action, revision: r.revision }));
          }}>{labels[action]}</button>)}
      </div>
      <ol className="max-h-48 overflow-auto text-sm">{r.history.map((h,i) => <li key={i}>{time(h.at)} · {status(h) || labels[h.action]}</li>)}</ol>
    </details>)}
  </section>;
}
