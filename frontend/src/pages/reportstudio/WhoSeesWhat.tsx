import { useCallback, useEffect, useState } from 'react';
import { Check } from 'lucide-react';
import { tl, useT, type TranslationKey } from '../../lib/i18n';
import { studio, type Person, type Words } from '../../lib/reportStudio';

/** Owner only: one row per person, one switch per report. A tap saves at once. */
export function WhoSeesWhat({ words }: { words: Words }) {
  const { t } = useT();
  const [data, setData] = useState<{ reports: string[]; people: Person[] } | null>(null);
  const [failed, setFailed] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState<{ id: string; text: string; bad?: boolean } | null>(null);

  const load = useCallback(async () => {
    setFailed(false);
    try { setData(await studio.people()); } catch { setData(null); setFailed(true); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  const choose = async (person: Person, reports: string[]) => {
    if (busy) return;
    setBusy(person.id); setMessage(null);
    try {
      const now = await studio.choose(person.id, reports);
      setData((d) => d && { ...d, people: d.people.map((p) => p.id === now.id ? now : p) });
      setMessage({ id: person.id, text: tl('Saved. It works right away.', 'Guardado. Ya está en efecto.') });
    } catch (e) {
      setMessage({ id: person.id, bad: true, text: e instanceof Error && e.message ? e.message : tl('Not saved. Try again.', 'No se guardó. Intente de nuevo.') });
      try { setData(await studio.people()); } catch { setData(null); setFailed(true); } // show what is really in force
    } finally { setBusy(null); }
  };

  if (failed) return <p className="studio__message studio__message--bad" role="alert">
    {tl('The list could not be read, so nothing is shown.', 'No se pudo leer la lista, así que no se muestra nada.')}{' '}
    <button type="button" className="studio__quiet" onClick={() => void load()}>{tl('Try again', 'Intentar de nuevo')}</button></p>;
  if (!data) return <p role="status" className="studio__lead">{tl('Loading your team…', 'Cargando su equipo…')}</p>;

  const staff = data.people.filter((p) => p.role !== 'owner');
  const owners = data.people.filter((p) => p.role === 'owner');
  return <section aria-label={tl('Who sees what', 'Quién ve qué')}>
    <p className="studio__lead" style={{ margin: '0 0 20px' }}>
      {tl('Tap a report to let someone open it. Tap again to take it away. Nobody sees anything here until you choose it. This does not change the other pages they already use.',
        'Toque un informe para que la persona pueda abrirlo. Toque otra vez para quitarlo. Nadie ve nada aquí hasta que usted lo elija. Esto no cambia las otras páginas que ya usan.')}</p>
    {!staff.length && <p className="studio__empty"><strong>{tl('You are the only one on the team', 'Usted es la única persona del equipo')}</strong>
      {tl('When you invite people in Settings, they appear here.', 'Cuando invite personas en Configuración, aparecerán aquí.')}</p>}
    <ul className="studio__people">
      {staff.map((p) => {
        const all = p.reports.length === p.can_have.length;
        return <li key={p.id} aria-busy={busy === p.id}>
          <div className="studio__person"><strong>{p.name}</strong><span>{t(`role.${p.role}` as TranslationKey)}</span></div>
          <div>
            <div className="studio__chips" role="group" aria-label={p.name}>
              {data.reports.filter((r) => p.can_have.includes(r)).map((r) => {
                const on = p.reports.includes(r);
                return <button key={r} type="button" className="studio__chip" aria-pressed={on} disabled={busy !== null}
                  onClick={() => void choose(p, on ? p.reports.filter((x) => x !== r) : [...p.reports, r])}>
                  {on && <Check size={15} aria-hidden="true" />}{words[`report.${r}`]}</button>;
              })}
              <button type="button" className="studio__quiet" disabled={busy !== null} onClick={() => void choose(p, all ? [] : p.can_have)}
                aria-label={`${all ? tl('Take all away from', 'Quitar todo a') : tl('Give all to', 'Dar todo a')} ${p.name}`}>
                {all ? tl('Take all away', 'Quitar todo') : tl('Give all', 'Dar todo')}</button>
            </div>
            {p.role === 'sales_rep' && <p className="studio__hint">{tl('Sales and money owed show only the customers assigned to this rep. Costs, profit and supplier bills are never offered to sales reps.',
              'Las ventas y el dinero pendiente muestran solo los clientes asignados a este vendedor. Los costos, la ganancia y las facturas de proveedores nunca se ofrecen a vendedores.')}</p>}
            {p.job_changed && <p className="studio__hint studio__hint--warn">{tl('This person has a new job, so their earlier reports were switched off. Choose again.',
              'Esta persona tiene un nuevo puesto, así que sus informes anteriores se apagaron. Elija de nuevo.')}</p>}
            {message?.id === p.id && <p role={message.bad ? 'alert' : 'status'} className={`studio__hint ${message.bad ? 'studio__hint--warn' : ''}`}>{message.text}</p>}
          </div>
        </li>;
      })}
    </ul>
    {owners.length > 0 && <p className="studio__hint">{tl('Always sees everything:', 'Siempre ve todo:')} {owners.map((o) => o.name).join(', ')}</p>}
  </section>;
}
