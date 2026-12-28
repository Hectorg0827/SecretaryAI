import { useEffect, useState } from 'react';
import { useAuth } from '../hooks/useAuth';
import { workspace, type ChecklistProgress, type KnowledgeDoc, type Person } from '../lib/workspace';

/** New-hire checklist, company rules in one place, and team progress for managers. */
export function OnboardingPage() {
  const { hasPermission } = useAuth();
  const isManager = hasPermission('manage_team_tasks');
  const [mine, setMine] = useState<ChecklistProgress[]>([]);
  const [rules, setRules] = useState<KnowledgeDoc[]>([]);
  const [team, setTeam] = useState<ChecklistProgress[]>([]);
  const [people, setPeople] = useState<Person[]>([]);
  const [hire, setHire] = useState({ user_id: '', start_date: '' });
  const [saved, setSaved] = useState('');
  const [error, setError] = useState('');

  const load = async () => {
    try {
      const result = await workspace.myOnboarding();
      setMine(result.checklists);
      setRules(result.company_rules);
    } catch {
      setError('Could not load your checklist.');
    }
    if (isManager) {
      workspace.teamOnboarding().then((r) => setTeam(r.checklists)).catch(() => setTeam([]));
      workspace.people().then((r) => setPeople(r.people)).catch(() => setPeople([]));
    }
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

  const nameOf = (id: string) => people.find((p) => p.id === id)?.full_name ?? 'Team member';
  const assign = async (event: React.FormEvent) => {
    event.preventDefault();
    setError(''); setSaved('');
    try {
      await workspace.assignOnboarding(hire.user_id, hire.start_date);
      setSaved(`${nameOf(hire.user_id)} has a checklist now.`);
      setHire({ user_id: '', start_date: '' });
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not give the checklist.');
    }
  };

  return (
    <div className="h-full overflow-y-auto p-6 space-y-6 text-ink">
      <h1 className="text-xl font-semibold">Getting started</h1>
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
      {mine.length === 0 && <p className="text-sm text-muted">You have no onboarding checklist.</p>}
      {mine.map((list) => (
        <section key={list.assignment_id} aria-label="My checklist" className="rounded-xl border border-line bg-white p-4">
          <p className="text-sm" role="status">{list.completed} of {list.total} done ({list.percent}%)</p>
          <ul className="mt-2 space-y-1 text-sm">
            {list.items.map((item) => (
              <li key={item.key} className="flex items-center justify-between gap-2">
                <span>{item.title} <span className="text-xs text-muted">· due {item.due_on} · {item.status.replace('_', ' ')}</span></span>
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
        {rules.length === 0 && <p className="text-sm text-muted">No company rules have been written yet.</p>}
        {rules.map((rule) => (
          <article key={rule.id} className="mt-2 rounded-xl border border-line bg-white p-3 text-sm">
            <h3 className="font-medium">{rule.title}</h3>
            <p className="whitespace-pre-line">{rule.body}</p>
          </article>
        ))}
      </section>

      {isManager && (
        <section aria-label="Team onboarding">
          <h2 className="font-medium">New hires</h2>
          <form onSubmit={assign} aria-label="Give a checklist" className="mt-2 flex flex-wrap items-end gap-2 text-sm">
            <label>New hire<br />
              <select required value={hire.user_id} onChange={(e) => setHire({ ...hire, user_id: e.target.value })} className="rounded-lg border px-3 py-1.5 text-slate-900">
                <option value="">Choose</option>
                {people.map((p) => <option key={p.id} value={p.id}>{p.full_name} ({p.role.replace(/_/g, ' ')})</option>)}
              </select>
            </label>
            <label>First day<br />
              <input required type="date" value={hire.start_date} onChange={(e) => setHire({ ...hire, start_date: e.target.value })} className="rounded-lg border px-3 py-1.5 text-slate-900" />
            </label>
            <button type="submit" className="rounded-lg bg-accent px-4 py-1.5 font-medium text-white hover:bg-accent-strong">Give the checklist for their job</button>
          </form>
          {saved && <p role="status" className="text-sm text-emerald-700">{saved}</p>}
          {team.length === 0 && <p className="text-sm text-muted">No checklists assigned.</p>}
          <ul className="text-sm space-y-1 mt-2">
            {team.map((list) => (
              <li key={list.assignment_id}>
                {nameOf(list.user_id)}, started {list.start_date}: {list.completed}/{list.total} done{list.overdue ? `, ${list.overdue} overdue` : ''}
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

export default OnboardingPage;
