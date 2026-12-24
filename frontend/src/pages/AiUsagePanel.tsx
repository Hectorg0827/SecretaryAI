import { useEffect, useState } from 'react';
import { Sparkles } from 'lucide-react';
import { api } from '../lib/api';

export interface AiUsage {
  month: string;
  percent_used: number | null;
  limit_reached: boolean;
  calls: number;
  tasks: { task: string; calls: number; cost_usd?: string }[];
  cost_usd?: string;
  limit_usd?: string | null;
}

export const AI_USAGE_PATH = '/api/admin/ai-usage';

const TASK_NAMES: Record<string, string> = {
  chat: 'Questions to Lola',
  classify_intent: 'Understanding each question',
  email_priority_batch: 'Sorting email',
  draft_email_reply: 'Drafting email replies',
  detect_action_proposal: 'Meeting follow-ups',
  morning_briefing: 'Morning briefing',
  weekly_report: 'Weekly report',
  conversation_summary: 'Remembering conversations',
  account_memory: 'Remembering accounts',
  setup_guidance: 'QuickBooks setup help',
  computer_use: 'Working in other apps',
};

const money = (value: string) => `$${Number(value).toFixed(2)}`;

/** Owner only: how much of this month's AI allowance has been used. Dollar
 * amounts appear only when the server sends them. */
export function AiUsagePanel() {
  const [data, setData] = useState<AiUsage | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let alive = true;
    api.get<AiUsage>(AI_USAGE_PATH)
      .then((value) => { if (alive) setData(value); })
      .catch(() => { if (alive) setFailed(true); });
    return () => { alive = false; };
  }, []);

  const used = data?.percent_used ?? null;
  const bar = data?.limit_reached ? 'bg-red-600' : used !== null && used >= 80 ? 'bg-amber-500' : 'bg-emerald-600';

  return (
    <section aria-label="AI use this month" className="bg-white rounded-xl border border-slate-200 p-4 space-y-3">
      <div className="flex items-center gap-2">
        <Sparkles size={16} className="text-slate-500" />
        <h2 className="text-sm font-semibold text-slate-700">AI use this month</h2>
      </div>
      {!data ? (
        <p className="text-sm text-slate-500" role={failed ? 'alert' : undefined}>
          {failed ? 'AI use is not available yet.' : 'Loading…'}
        </p>
      ) : (
        <>
          <p className="text-sm text-slate-700">
            {used === null ? 'No monthly limit is set.' : `${used}% of this month's allowance used.`}
            {data.cost_usd !== undefined && ` Cost so far: ${money(data.cost_usd)}`}
            {data.cost_usd !== undefined && data.limit_usd ? ` of ${money(data.limit_usd)}.` : ''}
          </p>
          {used !== null && (
            <div className="h-2 rounded-full bg-slate-100 overflow-hidden" role="progressbar"
              aria-label="AI allowance used" aria-valuemin={0} aria-valuemax={100} aria-valuenow={used}>
              <div className={`h-full ${bar}`} style={{ width: `${used}%` }} />
            </div>
          )}
          {data.limit_reached && (
            <p role="alert" className="text-sm text-red-700">
              The allowance is used up. Lola stops answering until the 1st, but reports and records still work.
            </p>
          )}
          {data.tasks.length === 0 ? (
            <p className="text-sm text-slate-500">No AI use recorded yet this month.</p>
          ) : (
            <table className="w-full text-sm">
              <thead>
                <tr className="text-left text-xs text-slate-500">
                  <th className="py-1 font-medium">What it was used for</th>
                  <th className="py-1 font-medium text-right">Times</th>
                  {data.cost_usd !== undefined && <th className="py-1 font-medium text-right">Cost</th>}
                </tr>
              </thead>
              <tbody>
                {data.tasks.map((row) => (
                  <tr key={row.task} className="border-t border-slate-100 text-slate-700">
                    <td className="py-1.5">{TASK_NAMES[row.task] ?? row.task}</td>
                    <td className="py-1.5 text-right tabular-nums">{row.calls}</td>
                    {data.cost_usd !== undefined && (
                      <td className="py-1.5 text-right tabular-nums">{row.cost_usd ? money(row.cost_usd) : '–'}</td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </>
      )}
    </section>
  );
}
