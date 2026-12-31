import { useEffect, useState } from 'react';
import { alertActions, type LolaFinding } from '../../lib/alertActions';
import { AlertActionBar } from './AlertActionBar';
import { tl, useT } from '../../lib/i18n';
import { FindingLines } from './FindingLines';

/** Lola's ranked findings (feed + compliance) with one-tap actions. */
export function LolaFindings() {
  useT();
  const [items, setItems] = useState<LolaFinding[] | null>(null);
  const [held, setHeld] = useState(0);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    alertActions.findings()
      .then((out) => {
        if (cancelled) return;
        if (!out || !Array.isArray(out.items) || !out.items.every((i) => i && i.finding && Array.isArray(i.finding.sources))) {
          setFailed(true);
          return;
        }
        setItems(out.items);
        setHeld(typeof out.held_back_count === 'number' ? out.held_back_count : 0);
      })
      .catch(() => { if (!cancelled) setFailed(true); });
    return () => { cancelled = true; };
  }, []);

  const remove = (id: string) => setItems((list) => (list ?? []).filter((item) => item.item_id !== id));

  return <section aria-labelledby="lola-findings-heading" className="rounded-xl border border-slate-200 bg-white p-4">
    <h3 id="lola-findings-heading" className="text-sm font-bold text-slate-900">{tl('What Lola found', 'Lo que Lola encontró')}</h3>
    {failed && <p role="alert" className="text-xs text-amber-800">{tl('Findings unavailable. No all-clear can be assumed.', 'Hallazgos no disponibles. No se puede asumir que todo está bien.')}</p>}
    {!failed && !items && <p className="text-xs text-slate-500">{tl('Loading…', 'Cargando…')}</p>}
    {items && items.length === 0 && <p className="text-xs text-slate-600">{tl('Nothing new to review.', 'Nada nuevo que revisar.')}</p>}
    <ul className="mt-2 divide-y divide-slate-100">
      {items?.map((item) => <li key={`${item.source}:${item.item_id}`} className="py-2">
        <p className="text-sm font-semibold text-slate-900">
          {item.urgency === 'urgent' && <span className="mr-1 rounded bg-red-100 px-1 text-[10px] text-red-800">{tl('Urgent', 'Urgente')}</span>}
          {item.title}
        </p>
        <FindingLines finding={item.finding} />
        <AlertActionBar source={item.source} itemId={item.item_id}
          canAct={!item.finding.needs_human_confirmation}
          onDone={(out) => { if (out.status === 'snoozed' || out.status === 'noted') remove(item.item_id); }} />
      </li>)}
    </ul>
    {held > 0 && <p className="mt-2 text-[11px] text-slate-500">
      {tl(`${held} routine item${held === 1 ? '' : 's'} shown less often because your team marked that kind of alert not relevant.`, `Avisos de rutina que se muestran menos porque su equipo los marcó como no relevantes: ${held}.`)}
    </p>}
  </section>;
}
