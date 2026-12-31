import { useEffect, useState } from 'react';
import { alertActions, type QuietHoursPrefs } from '../../lib/alertActions';
import { tl, useT } from '../../lib/i18n';

const browserZone = () => Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';

/** Per-user quiet hours: routine alerts wait for the morning, urgent ones still come through. */
export function QuietHoursSettings() {
  useT();
  const [prefs, setPrefs] = useState<QuietHoursPrefs | null>(null);
  const [status, setStatus] = useState('');

  useEffect(() => {
    alertActions.quietHours().then((p) => {
      if (!p || typeof p.timezone !== 'string') throw new Error('bad response');
      return p;
    }).then((p) => setPrefs(p.timezone === 'UTC' && !p.quiet_hours_enabled
      ? { ...p, timezone: browserZone() } : p)).catch(() => setStatus(tl('Quiet hours unavailable right now.', 'Las horas de silencio no están disponibles en este momento.')));
  }, []);

  if (!prefs) return <p className="text-sm text-slate-500">{status || tl('Loading quiet hours…', 'Cargando horas de silencio…')}</p>;
  const update = (patch: Partial<QuietHoursPrefs>) => setPrefs({ ...prefs, ...patch });
  const save = async () => {
    setStatus('');
    try {
      const { urgent_rules: _rules, ...body } = prefs;
      setPrefs(await alertActions.saveQuietHours(body));
      setStatus(tl('Saved.', 'Guardado.'));
    } catch {
      setStatus(tl('Could not save. Please try again.', 'No se pudo guardar. Inténtelo de nuevo.'));
    }
  };

  return <section aria-labelledby="quiet-hours-heading" className="space-y-2 text-sm text-slate-700">
    <h3 id="quiet-hours-heading" className="font-semibold text-slate-900">{tl('Quiet hours', 'Horas de silencio')}</h3>
    <label className="flex items-center gap-2">
      <input type="checkbox" checked={prefs.quiet_hours_enabled}
        onChange={(e) => update({ quiet_hours_enabled: e.target.checked })} />
      {tl('Hold routine alerts at night', 'Retener las alertas de rutina en la noche')}
    </label>
    <div className="flex flex-wrap gap-3">
      <label>{tl('From', 'Desde')} <input type="time" value={prefs.quiet_start} onChange={(e) => update({ quiet_start: e.target.value })}
        className="rounded border border-slate-300 px-1" /></label>
      <label>{tl('Until', 'Hasta')} <input type="time" value={prefs.quiet_end} onChange={(e) => update({ quiet_end: e.target.value })}
        className="rounded border border-slate-300 px-1" /></label>
    </div>
    <label className="flex items-center gap-2">
      <input type="checkbox" checked={prefs.quiet_weekends}
        onChange={(e) => update({ quiet_weekends: e.target.checked })} />
      {tl('Hold routine alerts on weekends', 'Retener las alertas de rutina los fines de semana')}
    </label>
    <label className="block">{tl('Time zone', 'Zona horaria')} <input value={prefs.timezone} onChange={(e) => update({ timezone: e.target.value })}
      className="rounded border border-slate-300 px-1" /></label>
    {prefs.urgent_rules && <p className="text-xs text-slate-500">{tl('Always sent right away', 'Siempre se envían de inmediato')}: {prefs.urgent_rules.join('; ')}.</p>}
    <button type="button" onClick={() => void save()}
      className="rounded-full bg-blue-600 px-3 py-1 text-xs font-semibold text-white">{tl('Save quiet hours', 'Guardar horas de silencio')}</button>
    {status && <p role="status" className="text-xs">{status}</p>}
  </section>;
}
