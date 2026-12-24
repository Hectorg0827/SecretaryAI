import { useEffect, useState } from 'react';
import { api } from '../../lib/api';
import { useT } from '../../lib/i18n';
import { useChatStore } from '../../stores/chatStore';

export interface AiMeterState {
  percent_used: number | null;
  your_percent: number | null;
  limit_reached: boolean;
  resets_on: string;
}

export const AI_METER_PATH = '/api/settings/ai-meter';
const REFRESH_MS = 120_000;
// The server saves a cost just after the answer ends.
const AFTER_ANSWER_MS = 2_000;

/** Everyone's meter: how much of the month's AI allowance the team has used,
 * and how much of that was this person. Hidden when there is no limit or the
 * server cannot say. */
export function AiMeter() {
  const { t, lang } = useT();
  const [state, setState] = useState<AiMeterState | null>(null);
  const answering = useChatStore((store) => store.isStreaming);

  useEffect(() => {
    let alive = true;
    const load = () => api.get<AiMeterState>(AI_METER_PATH)
      .then((value) => { if (alive) setState(value); })
      .catch(() => null);
    void load();
    const soon = answering ? undefined : setTimeout(() => { void load(); }, AFTER_ANSWER_MS);
    const timer = setInterval(() => { void load(); }, REFRESH_MS);
    return () => { alive = false; clearTimeout(soon); clearInterval(timer); };
  }, [answering]);

  if (typeof state?.percent_used !== 'number') return null;
  const used = state.percent_used;
  const resets = new Date(`${state.resets_on}T12:00:00`)
    .toLocaleDateString(lang === 'es' ? 'es' : 'en-US', { month: 'short', day: 'numeric' });
  const color = state.limit_reached ? 'bg-red-400' : used >= 80 ? 'bg-amber-400' : 'bg-emerald-400';

  return (
    <div className="px-3 py-2 rounded-lg bg-slate-800/60 text-[11px] text-slate-200 space-y-1.5">
      <div className="flex justify-between gap-2">
        <span>{t('aiMeter.title')}</span>
        <span className="tabular-nums whitespace-nowrap">{t('aiMeter.used', { percent: used })}</span>
      </div>
      <div className="h-1.5 rounded-full bg-slate-700 overflow-hidden" role="progressbar"
        aria-label={t('aiMeter.title')} aria-valuemin={0} aria-valuemax={100} aria-valuenow={used}>
        <div className={`h-full ${color}`} style={{ width: `${used}%` }} />
      </div>
      <div className="text-slate-300" role={state.limit_reached ? 'alert' : undefined}>
        {state.limit_reached
          ? t('aiMeter.full', { date: resets })
          : t('aiMeter.yours', { percent: state.your_percent ?? 0, date: resets })}
      </div>
    </div>
  );
}
