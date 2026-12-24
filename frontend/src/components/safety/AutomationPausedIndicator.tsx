import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { OctagonPause } from 'lucide-react';
import { AUTOMATION_CHANGED_EVENT, safetyApi, type AutomationState } from '../../lib/safety';
import { tl, useT } from '../../lib/i18n';

/** Red bar across the top of every page while automation is stopped. */
export function AutomationPausedIndicator() {
  useT();
  const [state, setState] = useState<AutomationState | null>(null);

  useEffect(() => {
    let alive = true;
    const load = () => {
      safetyApi.state().then((s) => { if (alive) setState(s); }).catch(() => { /* keep last */ });
    };
    const onChange = (e: Event) => setState((e as CustomEvent<AutomationState>).detail);
    load();
    const timer = setInterval(load, 60_000);
    window.addEventListener(AUTOMATION_CHANGED_EVENT, onChange);
    return () => {
      alive = false;
      clearInterval(timer);
      window.removeEventListener(AUTOMATION_CHANGED_EVENT, onChange);
    };
  }, []);

  if (!state?.paused) return null;
  const why = state.platform_emergency_stop
    ? tl('Lion BI has paused all automation for maintenance.', 'Lion BI pausó toda la automatización por mantenimiento.')
    : state.source === 'unavailable'
      ? tl('Lola cannot confirm automation is safe to run, so it is paused.', 'Lola no puede confirmar que sea seguro continuar, así que está en pausa.')
      : tl('Lola will not send, draft or change anything until it is turned back on.', 'Lola no enviará, redactará ni cambiará nada hasta que se encienda de nuevo.');
  return (
    <div role="status" aria-live="polite" data-testid="automation-paused-indicator"
      className="flex items-center gap-2 bg-red-600 px-4 py-2 text-sm font-medium text-white">
      <OctagonPause size={16} aria-hidden="true" />
      <span>{tl('Automation is stopped.', 'La automatización está detenida.')} {why}</span>
      {state.can_toggle && !state.platform_emergency_stop && (
        <Link to="/settings?tab=automation" className="ml-auto underline underline-offset-2">{tl('Turn back on', 'Encender')}</Link>
      )}
    </div>
  );
}
