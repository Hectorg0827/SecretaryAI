import { useEffect, useState } from 'react';
import { useAuth } from '../hooks/useAuth';
import { workspace, type ChecklistProgress, type KnowledgeDoc } from '../lib/workspace';

/** New-hire checklist, company rules in one place, and team progress for managers. */
export function OnboardingPage() {
  const { hasPermission } = useAuth();
  const isManager = hasPermission('manage_team_tasks');
  const [mine, setMine] = useState<ChecklistProgress[]>([]);
  const [rules, setRules] = useState<KnowledgeDoc[]>([]);
  const [team, setTeam] = useState<ChecklistProgress[]>([]);
  const [error, setError] = useState('');

  const load = async () => {
    try {
      const result = await workspace.myOnboarding();
      setMine(result.checklists);
      setRules(result.company_rules);
    } catch {
      setError('Could not load your checklist.');
    }
    if (isManager) workspace.teamOnboarding().then((r) => setTeam(r.checklists)).catch(() => setTeam([]));
  };
  useEffect(() => { void load(); }, [isManager]); // eslint-disable-line react-hooks/exhaustive-deps

  const complete = async (assignmentId: string, key: string) => {
    try {
      await workspace.completeItem(assignmentId, key);
      await load();
    } catch {
      setError('Could not mark that step done.');
    }
  };

  return (
    <div className="h-full overflow-y-auto p-6 space-y-6 text-slate-100">
      <h1 className="text-xl font-semibold">Getting started</h1>
      {error && <p role="alert" className="text-sm text-red-300">{error}</p>}
      {mine.length === 0 && <p className="text-sm text-slate-300">You have no onboarding checklist.</p>}
      {mine.map((list) => (
        <section key={list.assignment_id} aria-label="My checklist" className="rounded-xl border border-slate-600 p-4">
          <p className="text-sm" role="status">{list.completed} of {list.total} done ({list.percent}%)</p>
          <ul className="mt-2 space-y-1 text-sm">
            {list.items.map((item) => (
              <li key={item.key} className="flex items-center justify-between gap-2">
                <span>{item.title} <span className="text-xs text-slate-300">· due {item.due_on} · {item.status.replace('_', ' ')}</span></span>
                {item.status !== 'completed' && (
                  <button type="button" onClick={() => complete(list.assignment_id, item.key)}>Mark done</button>
                )}
              </li>
            ))}
          </ul>
        </section>
      ))}

      <section aria-label="Company rules">
        <h2 className="font-medium">Company rules</h2>
        {rules.length === 0 && <p className="text-sm text-slate-300">No company rules have been written yet.</p>}
        {rules.map((rule) => (
          <article key={rule.id} className="mt-2 rounded-xl border border-slate-600 p-3 text-sm">
            <h3 className="font-medium">{rule.title}</h3>
            <p className="whitespace-pre-line">{rule.body}</p>
          </article>
        ))}
      </section>

      {isManager && (
        <section aria-label="Team onboarding">
          <h2 className="font-medium">New hires</h2>
          {team.length === 0 && <p className="text-sm text-slate-300">No checklists assigned.</p>}
          <ul className="text-sm space-y-1 mt-2">
            {team.map((list) => (
              <li key={list.assignment_id}>
                Started {list.start_date}: {list.completed}/{list.total} done{list.overdue ? `, ${list.overdue} overdue` : ''}
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

export default OnboardingPage;
