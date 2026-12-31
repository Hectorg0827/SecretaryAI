import { useEffect, useState } from 'react';
import { localeFor, tl, useT } from '../../lib/i18n';
import { alertActions, type ScanRun } from '../../lib/alertActions';

function resultsText(results: Record<string, number>): string {
  const parts = Object.entries(results).map(([key, value]) => `${value} ${key.replace(/_/g, ' ')}`);
  return parts.length ? parts.join(', ') : tl('no counts recorded', 'sin conteos registrados');
}

/** "What Lola checked this week": scans that ran, when, and what they found. */
export function WhatLolaChecked() {
  const { lang } = useT();
  const [state, setState] = useState<{ checked: ScanRun[]; missing: ScanRun[] } | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    alertActions.checkedThisWeek()
      .then((out) => {
        if (cancelled) return;
        if (!out || !Array.isArray(out.checked) || !Array.isArray(out.not_checked_this_week)) {
          setFailed(true);
          return;
        }
        setState({ checked: out.checked, missing: out.not_checked_this_week });
      })
      .catch(() => { if (!cancelled) setFailed(true); });
    return () => { cancelled = true; };
  }, []);

  return <section aria-labelledby="lola-checked-heading" className="rounded-xl border border-slate-200 bg-white p-4">
    <h3 id="lola-checked-heading" className="text-sm font-bold text-slate-900">{tl('What Lola checked this week', 'Lo que Lola revisó esta semana')}</h3>
    {failed && <p role="alert" className="text-xs text-amber-800">{tl('Scan history unavailable right now.', 'El historial de revisiones no está disponible ahora.')}</p>}
    {!failed && !state && <p className="text-xs text-slate-500">{tl('Loading…', 'Cargando…')}</p>}
    {state && <>
      {state.checked.length === 0 && <p className="text-xs text-slate-600">{tl('No scans ran in the last 7 days.', 'No hubo revisiones en los últimos 7 días.')}</p>}
      <ul className="mt-2 space-y-1 text-xs text-slate-700">
        {state.checked.map((run) => <li key={run.scan}>
          <span className="font-semibold">{run.label}</span>{' — '}
          {run.last_run_at ? new Date(run.last_run_at).toLocaleString(localeFor(lang)) : tl('time unknown', 'hora desconocida')}{' · '}
          {resultsText(run.results)}
        </li>)}
      </ul>
      {state.missing.length > 0 && <p className="mt-2 text-[11px] text-slate-500">
        {tl('Not run this week:', 'No se hizo esta semana:')} {state.missing.map((run) => run.label).join(', ')}
      </p>}
    </>}
  </section>;
}
