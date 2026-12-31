import { useEffect, useState } from 'react';
import { api } from '../../lib/api';
import { tl, useT } from '../../lib/i18n';
import { Button, field, Section } from './fieldUi';

type Goal = { id: string; name: string; unit: 'cases' | 'dollars'; amount: number | null };
type Status = 'idle' | 'busy' | 'saved' | 'failed';

function GoalRow({ goal }: { goal: Goal }) {
  const [unit, setUnit] = useState(goal.unit);
  const [amount, setAmount] = useState(goal.amount?.toString() ?? '');
  const [status, setStatus] = useState<Status>('idle');
  const valid = amount.trim() === '' || (/^\d+$/.test(amount.trim()) && Number(amount) >= 1 && Number(amount) <= 100_000_000);
  async function save() {
    setStatus('busy');
    try { await api.put('/api/field/goals', { rep_id: goal.id, unit, amount: amount.trim() ? Number(amount) : null }); setStatus('saved'); } catch { setStatus('failed'); }
  }
  return <li className="flex flex-wrap items-center gap-2 py-3">
    <span className="min-w-32 flex-1 font-semibold text-slate-900">{goal.name}</span>
    <input className={`${field} w-32`} inputMode="numeric" value={amount} aria-label={tl(`Monthly goal for ${goal.name}`, `Meta mensual de ${goal.name}`)} placeholder={tl('No goal', 'Sin meta')}
      onChange={(e) => { setAmount(e.target.value); setStatus('idle'); }} />
    <select className={field} value={unit} aria-label={tl(`Cases or dollars for ${goal.name}`, `Cajas o dólares para ${goal.name}`)} onChange={(e) => { setUnit(e.target.value as Goal['unit']); setStatus('idle'); }}>
      <option value="cases">{tl('cases', 'cajas')}</option><option value="dollars">{tl('dollars', 'dólares')}</option></select>
    <Button kind="primary" disabled={!valid || status === 'busy'} onClick={() => void save()}>{tl('Save', 'Guardar')}</Button>
    <span role="status" className="w-full text-sm sm:w-auto">{!valid ? tl('Use a whole number.', 'Use un número entero.') : status === 'saved' ? tl('Saved', 'Guardado') : status === 'failed' ? tl('Not saved. Try again.', 'No se guardó. Intente de nuevo.') : ''}</span>
  </li>;
}

export function Goals() {
  useT();
  const [reps, setReps] = useState<Goal[] | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => { api.get<{ reps: Goal[] }>('/api/field/goals').then((r) => setReps(r.reps)).catch(() => setFailed(true)); }, []);
  return <Section title={tl('Monthly goal for each rep', 'Meta mensual de cada vendedor')}
    note={tl('The same goal repeats every month until you change it. Each rep sees green or red on their first page, compared with where they should be today. Cases are counted as QuickBooks quantities.', 'La misma meta se repite cada mes hasta que la cambie. Cada vendedor ve verde o rojo en su primera página, comparado con dónde debería estar hoy. Las cajas se cuentan según las cantidades de QuickBooks.')}>
    {failed ? <p role="alert">{tl('Goals could not be read.', 'No se pudieron leer las metas.')}</p> : !reps ? <p role="status">{tl('Loading…', 'Cargando…')}</p>
      : reps.length === 0 ? <p>{tl('Invite a sales rep first.', 'Primero invite a un vendedor.')}</p>
        : <ul className="divide-y divide-slate-100">{reps.map((g) => <GoalRow key={g.id} goal={g} />)}</ul>}
  </Section>;
}
