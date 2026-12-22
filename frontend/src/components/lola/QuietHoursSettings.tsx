import { useEffect, useState } from 'react';
import { alertActions, type QuietHoursPrefs } from '../../lib/alertActions';

const browserZone = () => Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC';

/** Per-user quiet hours: routine alerts wait for the morning, urgent ones still come through. */
export function QuietHoursSettings() {
  const [prefs, setPrefs] = useState<QuietHoursPrefs | null>(null);
  const [status, setStatus] = useState('');

  useEffect(() => {
    alertActions.quietHours().then((p) => {
      if (!p || typeof p.timezone !== 'string') throw new Error('bad response');
      return p;
    }).then((p) => setPrefs(p.timezone === 'UTC' && !p.quiet_hours_enabled
      ? { ...p, timezone: browserZone() } : p)).catch(() => setStatus('Quiet hours unavailable right now.'));
  }, []);

  if (!prefs) return <p className="text-sm text-slate-500">{status || 'Loading quiet hours…'}</p>;
  const update = (patch: Partial<QuietHoursPrefs>) => setPrefs({ ...prefs, ...patch });
  const save = async () => {
    setStatus('');
    try {
      const { urgent_rules: _rules, ...body } = prefs;
      setPrefs(await alertActions.saveQuietHours(body));
      setStatus('Saved.');
    } catch {
      setStatus('Could not save. Please try again.');
    }
  };

  return <section aria-labelledby="quiet-hours-heading" className="space-y-2 text-sm text-slate-700">
    <h3 id="quiet-hours-heading" className="font-semibold text-slate-900">Quiet hours</h3>
    <label className="flex items-center gap-2">
      <input type="checkbox" checked={prefs.quiet_hours_enabled}
        onChange={(e) => update({ quiet_hours_enabled: e.target.checked })} />
      Hold routine alerts at night
    </label>
    <div className="flex flex-wrap gap-3">
      <label>From <input type="time" value={prefs.quiet_start} onChange={(e) => update({ quiet_start: e.target.value })}
        className="rounded border border-slate-300 px-1" /></label>
      <label>Until <input type="time" value={prefs.quiet_end} onChange={(e) => update({ quiet_end: e.target.value })}
        className="rounded border border-slate-300 px-1" /></label>
    </div>
    <label className="flex items-center gap-2">
      <input type="checkbox" checked={prefs.quiet_weekends}
        onChange={(e) => update({ quiet_weekends: e.target.checked })} />
      Hold routine alerts on weekends
    </label>
    <label className="block">Time zone <input value={prefs.timezone} onChange={(e) => update({ timezone: e.target.value })}
      className="rounded border border-slate-300 px-1" /></label>
    {prefs.urgent_rules && <p className="text-xs text-slate-500">Always sent right away: {prefs.urgent_rules.join('; ')}.</p>}
    <button type="button" onClick={() => void save()}
      className="rounded-full bg-blue-600 px-3 py-1 text-xs font-semibold text-white">Save quiet hours</button>
    {status && <p role="status" className="text-xs">{status}</p>}
  </section>;
}
