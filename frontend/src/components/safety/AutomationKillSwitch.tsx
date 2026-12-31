import { useEffect, useState } from 'react';
import { Loader2, OctagonPause, Play } from 'lucide-react';
import toast from 'react-hot-toast';
import { announceAutomationChange, safetyApi, type AutomationState } from '../../lib/safety';
import { tl, useT } from '../../lib/i18n';

/** Settings section: one big red button that stops all automation. */
export function AutomationKillSwitch() {
  useT();
  const [state, setState] = useState<AutomationState | null>(null);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    safetyApi.state().then(setState).catch(() => setError(tl('Could not load the automation switch.', 'No se pudo cargar el control de automatización.')));
  }, []);

  const apply = async (fn: () => Promise<AutomationState>, done: string) => {
    setBusy(true);
    try {
      const next = await fn();
      setState(next);
      announceAutomationChange(next);
      setReason('');
      toast.success(done);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : tl('That did not work. Please try again.', 'No funcionó. Inténtelo de nuevo.'));
    } finally {
      setBusy(false);
    }
  };

  if (error) return <p className="text-sm text-red-700">{error}</p>;
  if (!state) return <Loader2 className="animate-spin text-slate-400" size={20} aria-label={tl('Loading', 'Cargando')} />;

  return (
    <div className="space-y-5">
      <div>
        <h2 className="text-lg font-semibold text-slate-900">{tl('Stop all automation', 'Detener toda la automatización')}</h2>
        <p className="mt-1 text-sm text-slate-600">
          {tl('One tap stops Lola from sending emails or messages, drafting, running workflows, using the computer or browser, and sending alerts. You can still read every report. Every stop and restart is recorded in the audit log.', 'Con un toque, Lola deja de enviar correos o mensajes, redactar, ejecutar flujos, usar la computadora o el navegador y enviar alertas. Usted puede seguir leyendo todos los informes. Cada pausa y reinicio queda en el registro de auditoría.')}
        </p>
      </div>

      {state.platform_emergency_stop && (
        <p className="rounded-lg bg-red-50 p-3 text-sm text-red-800">
          {tl('Lion BI has paused automation for every company. It will come back on automatically.', 'Lion BI pausó la automatización para todas las empresas. Volverá sola.')}
        </p>
      )}

      {state.paused ? (
        <div className="space-y-3">
          <p className="text-sm font-medium text-red-700" data-testid="automation-status">
            {tl('Automation is stopped', 'La automatización está detenida')}{state.reason ? ` — “${state.reason}”` : ''}.
          </p>
          <button type="button" disabled={busy || !state.can_toggle || state.platform_emergency_stop}
            onClick={() => apply(() => safetyApi.resume(), tl('Automation is back on', 'La automatización está encendida'))}
            className="inline-flex items-center gap-2 rounded-xl bg-emerald-600 px-6 py-3 text-base font-semibold text-white hover:bg-emerald-700 disabled:opacity-50">
            <Play size={18} aria-hidden="true" /> {tl('Turn automation back on', 'Encender la automatización')}
          </button>
        </div>
      ) : (
        <div className="space-y-3">
          <label className="block text-sm text-slate-700">
            {tl('Why are you stopping it? (optional)', '¿Por qué la detiene? (opcional)')}
            <input value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)}
              className="mt-1 block w-full max-w-md rounded-lg border border-slate-300 px-3 py-2 text-sm" />
          </label>
          <button type="button" disabled={busy || !state.can_toggle}
            onClick={() => apply(() => safetyApi.pause(reason), tl('All automation is stopped', 'Toda la automatización está detenida'))}
            className="inline-flex items-center gap-3 rounded-2xl bg-red-600 px-8 py-5 text-lg font-bold text-white shadow-lg hover:bg-red-700 focus-visible:outline-4 focus-visible:outline-red-300 disabled:opacity-50">
            <OctagonPause size={26} aria-hidden="true" /> {tl('Stop all automation', 'Detener toda la automatización')}
          </button>
          {!state.can_toggle && (
            <p className="text-sm text-slate-500">{tl('Only the owner can do this, unless the owner allows managers.', 'Solo el dueño puede hacer esto, a menos que autorice a los gerentes.')}</p>
          )}
        </div>
      )}

      {state.can_change_manager_access && (
        <label className="flex items-center gap-2 text-sm text-slate-700">
          <input type="checkbox" checked={state.allow_manager_toggle} disabled={busy}
            onChange={(e) => apply(() => safetyApi.setManagerAccess(e.target.checked), tl('Saved', 'Guardado'))} />
          {tl('Let managers stop and restart automation', 'Permitir que los gerentes detengan y reinicien la automatización')}
        </label>
      )}
    </div>
  );
}
