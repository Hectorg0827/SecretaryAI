import { useState, type FormEvent } from 'react';
import { api } from '../../../lib/api';
import type { InsightMeta } from '../registry';
import { ErrorState, InsightShell, LoadingState, useInsight } from '../ui';

export const meta: InsightMeta = {
  slug: 'goals-and-watch',
  title: 'Goals & watch',
  description: 'Company goals with progress from your sales, things Lola keeps an eye on, and research findings to confirm.',
  group: 'Growth',
  roles: ['owner', 'manager'],
};

export interface GoalProgress {
  state: string;
  actual?: string;
  target?: string | null;
  metric?: string | null;
  percent_complete?: string | null;
  expected_percent?: string | null;
  first_sale_date?: string | null;
  open_blockers: number;
  as_of?: string;
  explanation?: string;
}

export interface Goal {
  id: string;
  title: string;
  goal_type: string;
  status: string;
  deadline: string | null;
  brands: string[];
  states: string[];
  blockers: { text: string; resolved: boolean }[];
  created_via: string;
  progress: GoalProgress | null;
}

export interface WatchItem {
  id: string;
  topic: string;
  region: string;
  product_type: string;
  frequency: string;
  status: string;
  created_via: string;
  last_checked_at: string | null;
  feed_urls?: string[];
}

/** The shipped research adapter reads only the feed links set on an item. */
function FeedSetup({ item, onSave }: { item: WatchItem; onSave: (urls: string[]) => void }) {
  const [url, setUrl] = useState('');
  return (
    <form className="flex w-full flex-wrap items-center gap-2 text-xs text-amber-800" onSubmit={(e: FormEvent) => {
      e.preventDefault();
      if (url.trim()) onSave([...(item.feed_urls ?? []), url.trim()]);
    }}>
      <span>No source yet: research cannot check this until you add a news feed link (RSS or Atom, https).</span>
      <input aria-label={`Feed link for ${item.topic}`} value={url} onChange={(e) => setUrl(e.target.value)}
        placeholder="https://…/feed" className="flex-1 rounded-lg border px-2 py-1" />
      <button type="submit" className="rounded-lg border px-2 py-1 font-semibold">Add feed</button>
    </form>
  );
}

export interface Finding {
  id: string;
  title: string;
  source_url: string;
  excerpt?: string;
  verification_status: 'unverified' | 'confirmed' | 'rejected';
  published_at?: string | null;
}

const STATE_LABEL: Record<string, string> = {
  on_track: 'On track', behind: 'Behind', achieved: 'Achieved', missed: 'Missed',
  in_progress: 'In progress', no_target: 'No number target', no_sales_yet: 'No sales yet',
  first_sale_recorded: 'First sale recorded', unavailable: 'Sales data unavailable',
};

function GoalRow({ goal, onChange }: { goal: Goal; onChange: () => void }) {
  const [blocker, setBlocker] = useState('');
  const [error, setError] = useState<string | null>(null);
  const p = goal.progress;
  const act = (promise: Promise<unknown>) => promise.then(onChange).catch((e: unknown) =>
    setError(e instanceof Error ? e.message : 'Could not save'));
  return (
    <li className="rounded-xl border border-slate-200 bg-white p-4 space-y-2">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <div className="font-semibold text-slate-900">{goal.title}</div>
          <div className="text-xs text-slate-500">
            {goal.deadline ? `Deadline ${goal.deadline}` : 'No deadline'}
            {goal.brands.length > 0 && <> · Brands: {goal.brands.join(', ')}</>}
            {goal.states.length > 0 && <> · States: {goal.states.join(', ')}</>}
          </div>
        </div>
        {goal.status === 'proposed' ? (
          <button type="button" className="text-xs font-semibold rounded-lg bg-emerald-600 text-white px-3 py-1"
            onClick={() => act(api.post(`/api/leadership/goals/${goal.id}/confirm`, {}))}>
            Confirm goal (drafted by {goal.created_via === 'chat' ? 'Lola' : 'you'})
          </button>
        ) : (
          <span className="text-xs font-semibold rounded-lg bg-slate-100 px-2 py-1">
            {STATE_LABEL[p?.state ?? 'unavailable'] ?? p?.state}
          </span>
        )}
      </div>
      {p?.percent_complete != null && (
        <div className="text-sm text-slate-700">
          {p.actual} of {p.target} ({p.metric === 'cases' ? 'cases' : 'sales'}) — {p.percent_complete}% done,
          {' '}{p.expected_percent ?? '—'}% expected by today
        </div>
      )}
      {p?.first_sale_date && <div className="text-xs text-slate-500">First sale: {p.first_sale_date}</div>}
      {goal.blockers.filter((b) => !b.resolved).length > 0 && (
        <ul className="text-sm text-amber-800 list-disc pl-5">
          {goal.blockers.map((b, i) => !b.resolved && (
            <li key={i}>
              {b.text}{' '}
              <button type="button" className="text-xs underline"
                onClick={() => act(api.post(`/api/leadership/goals/${goal.id}/blockers/${i}/resolve`, {}))}>
                Mark solved
              </button>
            </li>
          ))}
        </ul>
      )}
      {goal.status !== 'proposed' && (
        <form className="flex gap-2" onSubmit={(e: FormEvent) => {
          e.preventDefault();
          if (blocker.trim()) act(api.post(`/api/leadership/goals/${goal.id}/blockers`, { text: blocker.trim() }).then(() => setBlocker('')));
        }}>
          <input aria-label={`New blocker for ${goal.title}`} value={blocker} onChange={(e) => setBlocker(e.target.value)}
            placeholder="Add a blocker" className="flex-1 rounded-lg border border-slate-300 px-2 py-1 text-sm" />
          <button type="submit" className="text-xs font-semibold rounded-lg border px-3">Add</button>
        </form>
      )}
      {error && <ErrorState message={error} />}
    </li>
  );
}

function NewGoal({ onSaved }: { onSaved: () => void }) {
  const [title, setTitle] = useState('');
  const [target, setTarget] = useState('');
  const [periodStart, setPeriodStart] = useState('');
  const [deadline, setDeadline] = useState('');
  const [brands, setBrands] = useState('');
  const [states, setStates] = useState('');
  const [error, setError] = useState<string | null>(null);
  const split = (v: string) => v.split(',').map((s) => s.trim()).filter(Boolean);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    const body: Record<string, unknown> = {
      title, goal_type: target ? 'sales_target' : 'launch',
      brands: split(brands), states: split(states),
    };
    if (target) { body.metric = 'net_sales'; body.target_value = target; }
    if (periodStart) body.period_start = periodStart;
    if (deadline) body.deadline = deadline;
    api.post('/api/leadership/goals', body)
      .then(() => { setTitle(''); setTarget(''); setPeriodStart(''); setDeadline(''); setBrands(''); setStates(''); onSaved(); })
      .catch((err: unknown) => setError(err instanceof Error ? err.message : 'Could not save'));
  };
  return (
    <form onSubmit={submit} className="rounded-xl border border-slate-200 bg-white p-4 grid gap-2 md:grid-cols-5">
      <input required aria-label="Goal" placeholder="Goal, e.g. Launch Cañita in NJ" value={title}
        onChange={(e) => setTitle(e.target.value)} className="md:col-span-2 rounded-lg border px-2 py-1 text-sm" />
      <input aria-label="Sales target in dollars" placeholder="Sales target $ (optional)" inputMode="decimal"
        value={target} onChange={(e) => setTarget(e.target.value)} className="rounded-lg border px-2 py-1 text-sm" />
      <label className="text-xs text-slate-600">Goal period start<input aria-label="Goal period start" type="date" value={periodStart} onChange={e => setPeriodStart(e.target.value)} className="block w-full rounded-lg border px-2 py-1 text-sm" /></label>
      <input aria-label="Deadline" type="date" value={deadline} onChange={(e) => setDeadline(e.target.value)}
        className="rounded-lg border px-2 py-1 text-sm" />
      <input aria-label="Brands" placeholder="Brands (comma separated)" value={brands}
        onChange={(e) => setBrands(e.target.value)} className="rounded-lg border px-2 py-1 text-sm" />
      <input aria-label="States" placeholder="States, e.g. NJ, NY" value={states}
        onChange={(e) => setStates(e.target.value)} className="rounded-lg border px-2 py-1 text-sm" />
      <button type="submit" className="rounded-lg bg-blue-600 text-white text-sm font-semibold px-3 py-1">Add goal</button>
      {error && <div className="md:col-span-5"><ErrorState message={error} /></div>}
    </form>
  );
}

function WatchSection() {
  const items = useInsight<{ watch_items: WatchItem[]; research_enabled: boolean }>('/api/leadership/watch-items');
  const findings = useInsight<{ findings: Finding[] }>('/api/leadership/research/findings?status=unverified');
  const [topic, setTopic] = useState('');
  const [region, setRegion] = useState('');
  const [feed, setFeed] = useState('');
  const [error, setError] = useState<string | null>(null);
  const reload = () => { items.reload(); findings.reload(); };
  const act = (promise: Promise<unknown>) => promise.then(reload).catch((e: unknown) =>
    setError(e instanceof Error ? e.message : 'Could not save'));
  return (
    <section className="space-y-3">
      <h2 className="text-lg font-semibold text-slate-900">Things Lola keeps an eye on</h2>
      {items.data && !items.data.research_enabled && (
        <p className="text-xs text-slate-500">Background research is switched off on this server, so nothing is checked yet.</p>
      )}
      {items.loading && <LoadingState />}
      {items.error && <ErrorState message={items.error} onRetry={items.reload} />}
      <ul className="space-y-2">
        {items.data?.watch_items.map((w) => (
          <li key={w.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-white px-3 py-2 text-sm">
            <span>{w.topic}{w.region && ` · ${w.region}`}{w.product_type && ` · ${w.product_type}`} · {w.frequency}</span>
            {w.status === 'proposed' ? (
              <button type="button" className="text-xs font-semibold rounded-lg bg-emerald-600 text-white px-3 py-1"
                onClick={() => act(api.post(`/api/leadership/watch-items/${w.id}/confirm`, {}))}>Confirm</button>
            ) : (
              <span className="flex gap-2">
                <button type="button" className="text-xs underline"
                  onClick={() => act(api.patch(`/api/leadership/watch-items/${w.id}`, { status: w.status === 'paused' ? 'active' : 'paused' }))}>
                  {w.status === 'paused' ? 'Resume' : 'Pause'}
                </button>
                <button type="button" className="text-xs underline"
                  onClick={() => act(api.patch(`/api/leadership/watch-items/${w.id}`, { status: 'archived' }))}>Remove</button>
              </span>
            )}
            {w.status !== 'archived' && (w.feed_urls ?? []).length === 0 && (
              <FeedSetup item={w} onSave={(urls) => act(api.patch(`/api/leadership/watch-items/${w.id}`, { feed_urls: urls }))} />
            )}
          </li>
        ))}
      </ul>
      <form className="flex flex-wrap gap-2" onSubmit={(e: FormEvent) => {
        e.preventDefault();
        if (topic.trim()) act(api.post('/api/leadership/watch-items', {
          topic: topic.trim(), region: region.trim(), feed_urls: feed.trim() ? [feed.trim()] : [],
        }).then(() => { setTopic(''); setRegion(''); setFeed(''); }));
      }}>
        <input aria-label="Watch topic" placeholder="Topic, e.g. RTD rules" value={topic} onChange={(e) => setTopic(e.target.value)}
          className="flex-1 rounded-lg border px-2 py-1 text-sm" />
        <input aria-label="Watch region" placeholder="Region, e.g. NJ" value={region} onChange={(e) => setRegion(e.target.value)}
          className="w-32 rounded-lg border px-2 py-1 text-sm" />
        <input aria-label="Watch feed link" placeholder="News feed link (https, RSS/Atom)" value={feed}
          onChange={(e) => setFeed(e.target.value)} className="flex-1 rounded-lg border px-2 py-1 text-sm" />
        <button type="submit" className="rounded-lg border text-sm font-semibold px-3">Add</button>
      </form>
      <h3 className="text-sm font-semibold text-slate-900">Findings to check (not facts until you confirm)</h3>
      {findings.error && <ErrorState message={findings.error} onRetry={findings.reload} />}
      {findings.data && findings.data.findings.length === 0 && <p className="text-sm text-slate-500">Nothing waiting.</p>}
      <ul className="space-y-2">
        {findings.data?.findings.map((f) => (
          <li key={f.id} className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-sm space-y-1">
            <div className="font-medium">{f.title}</div>
            <a className="text-xs underline break-all" href={f.source_url} target="_blank" rel="noopener noreferrer">{f.source_url}</a>
            <div className="flex gap-3">
              <button type="button" className="text-xs font-semibold underline"
                onClick={() => act(api.post(`/api/leadership/research/findings/${f.id}/review`, { decision: 'confirmed' }))}>Confirm</button>
              <button type="button" className="text-xs underline"
                onClick={() => act(api.post(`/api/leadership/research/findings/${f.id}/review`, { decision: 'rejected' }))}>Reject</button>
            </div>
          </li>
        ))}
      </ul>
      {error && <ErrorState message={error} />}
    </section>
  );
}

export default function GoalsWatchInsight() {
  const goals = useInsight<{ goals: Goal[] }>('/api/leadership/goals');
  return (
    <InsightShell title={meta.title} description={meta.description}>
      <section className="space-y-3">
        <h2 className="text-lg font-semibold text-slate-900">Company goals</h2>
        <p className="text-xs text-slate-500">Progress uses QuickBooks invoices (brand = your brand setting; state = customer billing state). Not GL-reconciled.</p>
        <NewGoal onSaved={goals.reload} />
        {goals.loading && <LoadingState />}
        {goals.error && <ErrorState message={goals.error} onRetry={goals.reload} />}
        {goals.data && goals.data.goals.length === 0 && <p className="text-sm text-slate-500">No goals yet. Add one above or tell Lola.</p>}
        <ul className="space-y-2">
          {goals.data?.goals.map((g) => <GoalRow key={g.id} goal={g} onChange={goals.reload} />)}
        </ul>
      </section>
      <WatchSection />
    </InsightShell>
  );
}
