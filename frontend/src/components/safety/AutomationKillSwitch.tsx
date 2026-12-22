import { useEffect, useState } from 'react';
import { Loader2, OctagonPause, Play } from 'lucide-react';
import toast from 'react-hot-toast';
import { announceAutomationChange, safetyApi, type AutomationState } from '../../lib/safety';

/** Settings section: one big red button that stops all automation. */
export function AutomationKillSwitch() {
  const [state, setState] = useState<AutomationState | null>(null);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    safetyApi.state().then(setState).catch(() => setError('Could not load the automation switch.'));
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
      toast.error(e instanceof Error ? e.message : 'That did not work. Please try again.');
    } finally {
      setBusy(false);
    }
  };

  if (error) return <p className="text-sm text-red-700">{error}</p>;
  if (!state) return <Loader2 className="animate-spin text-slate-400" size={20} aria-label="Loading" />;

  return (
    <div className="space-y-5">
      <div>
        <h2 className="text-lg font-semibold text-slate-900">Stop all automation</h2>
        <p className="mt-1 text-sm text-slate-600">
          One tap stops Lola from sending emails or messages, drafting, running workflows,
          using the computer or browser, and sending alerts. You can still read every report.
          Every stop and restart is recorded in the audit log.
        </p>
      </div>

      {state.platform_emergency_stop && (
        <p className="rounded-lg bg-red-50 p-3 text-sm text-red-800">
          Lion BI has paused automation for every company. It will come back on automatically.
        </p>
      )}

      {state.paused ? (
        <div className="space-y-3">
          <p className="text-sm font-medium text-red-700" data-testid="automation-status">
            Automation is stopped{state.reason ? ` — “${state.reason}”` : ''}.
          </p>
          <button type="button" disabled={busy || !state.can_toggle || state.platform_emergency_stop}
            onClick={() => apply(() => safetyApi.resume(), 'Automation is back on')}
            className="inline-flex items-center gap-2 rounded-xl bg-emerald-600 px-6 py-3 text-base font-semibold text-white hover:bg-emerald-700 disabled:opacity-50">
            <Play size={18} aria-hidden="true" /> Turn automation back on
          </button>
        </div>
      ) : (
        <div className="space-y-3">
          <label className="block text-sm text-slate-700">
            Why are you stopping it? (optional)
            <input value={reason} maxLength={500} onChange={(e) => setReason(e.target.value)}
              className="mt-1 block w-full max-w-md rounded-lg border border-slate-300 px-3 py-2 text-sm" />
          </label>
          <button type="button" disabled={busy || !state.can_toggle}
            onClick={() => apply(() => safetyApi.pause(reason), 'All automation is stopped')}
            className="inline-flex items-center gap-3 rounded-2xl bg-red-600 px-8 py-5 text-lg font-bold text-white shadow-lg hover:bg-red-700 focus-visible:outline-4 focus-visible:outline-red-300 disabled:opacity-50">
            <OctagonPause size={26} aria-hidden="true" /> Stop all automation
          </button>
          {!state.can_toggle && (
            <p className="text-sm text-slate-500">Only the owner can do this, unless the owner allows managers.</p>
          )}
        </div>
      )}

      {state.can_change_manager_access && (
        <label className="flex items-center gap-2 text-sm text-slate-700">
          <input type="checkbox" checked={state.allow_manager_toggle} disabled={busy}
            onChange={(e) => apply(() => safetyApi.setManagerAccess(e.target.checked), 'Saved')} />
          Let managers stop and restart automation
        </label>
      )}
    </div>
  );
}
