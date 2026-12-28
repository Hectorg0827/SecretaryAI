import { useCallback, useEffect, useState } from 'react';
import { useAuth } from '../hooks/useAuth';
import {
  formatDue, workspace, type Person, type ScheduleSuggestion, type TaskSummary, type TeamTask,
} from '../lib/workspace';

const STATUS_LABEL: Record<TeamTask['status'], string> = {
  open: 'To do', in_progress: 'In progress', done: 'Done', cancelled: 'Cancelled',
};

const isLive = (task: TeamTask) => task.status === 'open' || task.status === 'in_progress';
const isOverdue = (task: TeamTask) => !!task.due_at && new Date(task.due_at).getTime() < Date.now();

/** "My tasks" for everyone; a team view and assignment for owners/managers. */
export function Tasks() {
  const { hasPermission } = useAuth();
  const isManager = hasPermission('manage_team_tasks');
  const [scope, setScope] = useState<'mine' | 'team'>('mine');
  const [tasks, setTasks] = useState<TeamTask[]>([]);
  const [summary, setSummary] = useState<TaskSummary | null>(null);
  const [people, setPeople] = useState<Person[]>([]);
  const [plan, setPlan] = useState<ScheduleSuggestion[]>([]);
  const [title, setTitle] = useState('');
  const [assignee, setAssignee] = useState('');
  const [due, setDue] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setError('');
    try {
      const result = await workspace.tasks(scope);
      setTasks(result.tasks);
      setSummary(result.summary);
    } catch {
      setError('Could not load tasks.');
    }
  }, [scope]);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => {
    if (isManager) workspace.people().then((r) => setPeople(r.people)).catch(() => setPeople([]));
  }, [isManager]);

  const nameOf = (id: string) => people.find((p) => p.id === id)?.full_name || 'Me';

  const create = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!title.trim()) return;
    setBusy(true);
    setError('');
    try {
      await workspace.createTask({
        title: title.trim(),
        ...(assignee ? { assigned_to: assignee } : {}),
        ...(due ? { due_at: new Date(`${due}T17:00:00`).toISOString() } : {}),
      });
      setTitle(''); setDue(''); setAssignee('');
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not create the task.');
    } finally {
      setBusy(false);
    }
  };

  const move = async (task: TeamTask, status: TeamTask['status']) => {
    setError('');
    try {
      await workspace.updateTask(task.id, { status });
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not update the task.');
    }
  };

  const suggest = async () => {
    try {
      setPlan((await workspace.schedule()).suggestions);
    } catch {
      setError('Could not build a schedule suggestion.');
    }
  };

  return (
    <div className="h-full overflow-y-auto p-6 space-y-5 text-ink">
      <header className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold">{scope === 'team' ? 'Team tasks' : 'My tasks'}</h1>
          {summary && (
            <p className="text-sm text-muted" role="status">
              {summary.open} open · {summary.overdue} overdue · {summary.due_this_week} due this week
            </p>
          )}
        </div>
        <div className="flex gap-2">
          {isManager && (
            <button type="button" className="rounded-lg border px-3 py-1.5 text-sm"
              aria-pressed={scope === 'team'}
              onClick={() => setScope(scope === 'team' ? 'mine' : 'team')}>
              {scope === 'team' ? 'Show my tasks' : 'Show team view'}
            </button>
          )}
          <button type="button" className="rounded-lg border px-3 py-1.5 text-sm" onClick={suggest}>
            Suggest my week
          </button>
        </div>
      </header>

      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}

      <form onSubmit={create} className="flex flex-wrap items-end gap-2" aria-label="New task">
        <label className="flex flex-col text-sm">Task
          <input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200}
            className="rounded-lg border px-3 py-1.5 text-slate-900" placeholder="What needs doing?" />
        </label>
        {isManager && (
          <label className="flex flex-col text-sm">Assign to
            <select value={assignee} onChange={(e) => setAssignee(e.target.value)}
              className="rounded-lg border px-3 py-1.5 text-slate-900">
              <option value="">Me</option>
              {people.map((p) => <option key={p.id} value={p.id}>{p.full_name || p.role} ({p.role.replace(/_/g, ' ')})</option>)}
            </select>
          </label>
        )}
        <label className="flex flex-col text-sm">Due
          <input type="date" value={due} onChange={(e) => setDue(e.target.value)}
            className="rounded-lg border px-3 py-1.5 text-slate-900" />
        </label>
        <button type="submit" disabled={busy || !title.trim()}
          className="rounded-lg bg-accent px-4 py-1.5 text-sm font-medium text-white hover:bg-accent-strong disabled:opacity-50">
          Add task
        </button>
      </form>

      {plan.length > 0 && (
        <section aria-label="Suggested schedule" className="rounded-xl border border-line bg-white p-4">
          <h2 className="font-medium">Suggested work blocks (not booked on any calendar)</h2>
          <ul className="mt-2 text-sm space-y-1">
            {plan.map((s) => (
              <li key={s.task_id}>{new Date(s.suggested_start).toLocaleString()} — {s.title}</li>
            ))}
          </ul>
        </section>
      )}

      <ul className="space-y-2" aria-label="Tasks">
        {tasks.length === 0 && <li className="text-sm text-muted">No tasks yet.</li>}
        {tasks.map((task) => (
          <li key={task.id} className="rounded-xl border border-line bg-white p-3 flex flex-wrap items-center justify-between gap-2">
            <div>
              <p className="font-medium">{task.title}</p>
              <p className="text-xs text-muted">
                {STATUS_LABEL[task.status]} · {formatDue(task.due_at)}
                {task.source === 'lola_alert' && ' · from a Lola alert'}
                {scope === 'team' && ` · ${nameOf(task.assigned_to)}`}
              </p>
              {isLive(task) && task.last_reminded_at && (
                <p className="text-xs text-amber-800" role="status">
                  Lola reminded {scope === 'team' ? 'them' : 'you'} on {formatDue(task.last_reminded_at)}
                  {isOverdue(task) ? ' · overdue' : ''}
                </p>
              )}
            </div>
            <div className="flex gap-2 text-sm">
              {task.status === 'open' && <button type="button" onClick={() => move(task, 'in_progress')}>Start</button>}
              {(task.status === 'open' || task.status === 'in_progress') && (
                <button type="button" onClick={() => move(task, 'done')}>Mark done</button>
              )}
              {isManager && (task.status === 'done' || task.status === 'cancelled') && (
                <button type="button" onClick={() => move(task, 'open')}>Reopen</button>
              )}
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}

export default Tasks;
