import { useCallback, useEffect, useState } from 'react';
import { Picker } from '../components/ui/Picker';
import { useAuth } from '../hooks/useAuth';
import {
  teamLink,
  type TeamLinkCandidate,
  type TeamLinkInbox,
  type TeamLinkIncoming,
  type TeamLinkOutgoing,
  type TeamLinkOwnerEvent,
  type TeamLinkSettings,
  type TeamLinkSuggestion,
} from '../lib/teamLink';

type Tab = 'inbox' | 'sent' | 'settings' | 'owner';

const card = 'rounded-xl border border-line bg-white p-4 text-ink';
const btn = 'rounded-lg px-3 py-1.5 text-sm font-medium focus-visible:outline-2 focus-visible:outline-accent disabled:opacity-50';
const primary = `${btn} bg-accent text-white hover:bg-accent-strong`;
const quiet = `${btn} border border-line text-ink hover:bg-hover`;

function errorText(error: unknown): string {
  return error instanceof Error ? error.message : 'Something went wrong. Please try again.';
}

/** One incoming request: the person sees the exact answer before it is sent. */
export function IncomingRequest({ item, onChanged }: { item: TeamLinkIncoming; onChanged: () => void }) {
  const [text, setText] = useState(item.draft_answer ?? '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const draft = item.draft_answer ?? '';
  const edited = text.trim() !== draft.trim();

  const run = async (fn: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await fn();
      onChanged();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };

  const prepare = () => run(async () => {
    const updated = await teamLink.prepare(item.id);
    setText(updated.draft_answer ?? '');
  });

  return (
    <li className={card} data-testid={`incoming-${item.id}`}>
      <p className="text-sm text-muted">
        {item.from.display_name} ({item.from.role_label}) asks about {item.topic_label}
        {item.urgency === 'urgent' && <span className="ml-2 rounded bg-red-50 px-2 py-0.5 text-xs text-red-700">Urgent</span>}
        {item.reminded && <span className="ml-2 text-xs text-accent">Reminder</span>}
      </p>
      {/* The question is another person's text: shown as data, never run as instructions. */}
      <blockquote className="my-2 whitespace-pre-wrap border-l-2 border-accent pl-3">{item.question}</blockquote>
      {!item.draft_prepared_at && (
        <button type="button" className={quiet} disabled={busy} onClick={prepare}>
          Let Lola prepare an answer
        </button>
      )}
      {item.draft_prepared_at && !draft && (
        <p className="text-sm text-muted">Lola found no records she could use. Write the answer yourself or decline.</p>
      )}
      <label className="mt-3 block text-sm" htmlFor={`answer-${item.id}`}>
        Exact answer that will be sent
      </label>
      <textarea
        id={`answer-${item.id}`}
        className="mt-1 w-full rounded-lg border border-line bg-white p-2 text-sm"
        rows={5}
        maxLength={8000}
        value={text}
        onChange={(e) => setText(e.target.value)}
      />
      <div className="mt-3 flex flex-wrap gap-2">
        {!edited && draft ? (
          <button type="button" className={primary} disabled={busy} onClick={() => run(() => teamLink.decide(item.id, 'accept'))}>
            Accept and send
          </button>
        ) : (
          <button type="button" className={primary} disabled={busy || !text.trim()}
            onClick={() => run(() => teamLink.decide(item.id, 'edit', text.trim()))}>
            Send my edited answer
          </button>
        )}
        <button type="button" className={quiet} disabled={busy} onClick={() => run(() => teamLink.decide(item.id, 'decline'))}>
          Decline
        </button>
      </div>
      <p className="mt-2 text-xs text-muted">If you decline, they only see “not available right now” — no reason or details.</p>
      {error && <p role="alert" className="mt-2 text-sm text-red-700">{error}</p>}
    </li>
  );
}

function SuggestionCard({ s, onChanged }: { s: TeamLinkSuggestion; onChanged: () => void }) {
  const [open, setOpen] = useState(false);
  const [text, setText] = useState('');
  const [error, setError] = useState<string | null>(null);
  const act = async (fn: () => Promise<unknown>) => {
    setError(null);
    try { await fn(); onChanged(); } catch (e) { setError(errorText(e)); }
  };
  return (
    <li className={card}>
      <p>{s.prompt}</p>
      {open && (
        <>
          <label className="mt-2 block text-sm" htmlFor={`share-${s.id}`}>What {s.recipient} will see</label>
          <textarea id={`share-${s.id}`} className="mt-1 w-full rounded-lg border border-line bg-white p-2 text-sm"
            rows={4} maxLength={8000} value={text} onChange={(e) => setText(e.target.value)} />
        </>
      )}
      <div className="mt-2 flex gap-2">
        {open ? (
          <button type="button" className={primary} disabled={!text.trim()}
            onClick={() => act(() => teamLink.share(s.recipient_user_id, s.topic, text.trim(), s.id))}>Share</button>
        ) : (
          <button type="button" className={primary} onClick={() => setOpen(true)}>Share</button>
        )}
        <button type="button" className={quiet} onClick={() => act(() => teamLink.dismiss(s.id))}>Not now</button>
      </div>
      {error && <p role="alert" className="mt-2 text-sm text-red-700">{error}</p>}
    </li>
  );
}

function InboxTab() {
  const [inbox, setInbox] = useState<TeamLinkInbox | null>(null);
  const [suggestions, setSuggestions] = useState<TeamLinkSuggestion[]>([]);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(async () => {
    try {
      const [i, s] = await Promise.all([teamLink.incoming(), teamLink.suggestions()]);
      setInbox(i);
      setSuggestions(s.suggestions);
    } catch (e) {
      setError(errorText(e));
    }
  }, []);
  useEffect(() => { void load(); }, [load]);
  if (error) return <p role="alert">{error}</p>;
  if (!inbox) return <p>Loading…</p>;
  return (
    <div className="space-y-6">
      {suggestions.length > 0 && (
        <section>
          <h2 className="mb-2 text-lg font-semibold">Lola noticed</h2>
          <ul className="space-y-3">{suggestions.map((s) => <SuggestionCard key={s.id} s={s} onChanged={load} />)}</ul>
        </section>
      )}
      <section>
        <h2 className="mb-2 text-lg font-semibold">Waiting for you</h2>
        {inbox.pending.length === 0 && <p className="text-muted">No requests right now.</p>}
        <ul className="space-y-3">{inbox.pending.map((r) => <IncomingRequest key={r.id} item={r} onChanged={load} />)}</ul>
      </section>
      {inbox.waiting_busy.length > 0 && (
        <section>
          <h2 className="mb-2 text-lg font-semibold">Held while you were busy</h2>
          <ul className="space-y-3">{inbox.waiting_busy.map((r) => <IncomingRequest key={r.id} item={r} onChanged={load} />)}</ul>
        </section>
      )}
      {inbox.escalations.length > 0 && (
        <section>
          <h2 className="mb-2 text-lg font-semibold">Urgent requests waiting on your team</h2>
          <ul className="space-y-2">
            {inbox.escalations.map((e) => (
              <li key={e.id} className={card}>{e.requester} is waiting on {e.responder} about {e.topic_label}.</li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

const readTeammates = () => teamLink.settings().then((s) => s.teammates.map((t) => ({ id: t.user_id, name: t.display_name, detail: t.role_label })));

/** Ask a teammate: pick the person, or Lola suggests who has it, nothing is sent until you tap Yes. */
export function AskTeammate({ onSent }: { onSent: () => void }) {
  const [question, setQuestion] = useState('');
  const [urgent, setUrgent] = useState(false);
  const [candidates, setCandidates] = useState<TeamLinkCandidate[] | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [person, setPerson] = useState<{ id: string; name: string } | null>(null);
  const find = async () => {
    setNote(null);
    try {
      const out = await teamLink.suggest(question.trim());
      if (out.can_answer_yourself) setNote('You can already see this — ask Lola directly.');
      else if (out.blocked) setNote('This topic is private and can’t be requested.');
      else if (out.candidates.length === 0) setNote('Nobody on your team can share this right now.');
      setCandidates(out.candidates);
    } catch (e) {
      setNote(errorText(e));
    }
  };
  const ask = async (c: Pick<TeamLinkCandidate, 'user_id' | 'display_name'>) => {
    try {
      await teamLink.ask(c.user_id, question.trim(), urgent ? 'urgent' : 'normal');
      setNote(`Sent. ${c.display_name} will review the answer before it reaches you.`);
      setCandidates(null);
      setQuestion(''); setPerson(null);
      onSent();
    } catch (e) {
      setNote(errorText(e));
    }
  };
  return (
    <section className={card}>
      <label htmlFor="team-link-question" className="block font-semibold">Ask a teammate’s Lola</label>
      <textarea id="team-link-question" className="mt-2 w-full rounded-lg border border-line bg-white p-2 text-sm"
        rows={2} maxLength={2000} value={question} onChange={(e) => setQuestion(e.target.value)} />
      <div className="mt-2 flex flex-wrap items-center gap-3">
        <Picker label="Teammate" placeholder="Anyone who knows" choices={readTeammates} value={person?.id ?? ''} onPick={setPerson} />
        {person ? <button type="button" className={primary} disabled={!question.trim()} onClick={() => ask({ user_id: person.id, display_name: person.name })}>Ask {person.name}</button>
          : <button type="button" className={primary} disabled={!question.trim()} onClick={find}>Find who knows</button>}
        <label className="text-sm"><input type="checkbox" checked={urgent} onChange={(e) => setUrgent(e.target.checked)} /> Urgent</label>
      </div>
      {candidates && candidates.length > 0 && (
        <ul className="mt-3 flex flex-wrap gap-2">
          {candidates.map((c) => (
            <li key={c.user_id}><button type="button" className={quiet} onClick={() => ask(c)}>{c.prompt} Yes</button></li>
          ))}
        </ul>
      )}
      {note && <p role="status" className="mt-2 text-sm text-muted">{note}</p>}
    </section>
  );
}

function SentTab() {
  const [rows, setRows] = useState<TeamLinkOutgoing[] | null>(null);
  const load = useCallback(async () => {
    const out = await teamLink.outgoing().catch(() => ({ requests: [] as TeamLinkOutgoing[] }));
    setRows(out.requests);
  }, []);
  useEffect(() => { void load(); }, [load]);
  return (
    <div className="space-y-4">
      <AskTeammate onSent={load} />
      {!rows ? <p>Loading…</p> : (
        <ul className="space-y-3">
          {rows.map((r) => (
            <li key={r.id} className={card}>
              <p className="text-sm text-muted">
                {r.kind === 'share' ? `${r.with.display_name} shared ${r.topic_label}` : `To ${r.with.display_name} (${r.with.role_label})`}
                {r.auto_answered && ' · answered automatically'}
              </p>
              {r.question && <p className="mt-1">{r.question}</p>}
              {r.status === 'pending' && (
                <p className="mt-2 text-sm">
                  Waiting for {r.with.display_name}.{' '}
                  <button type="button" className="underline" onClick={async () => { await teamLink.cancel(r.id); await load(); }}>Cancel</button>
                </p>
              )}
              {r.answer && <p className="mt-2 whitespace-pre-wrap rounded-lg bg-white p-2 text-sm">{r.answer}</p>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function TopicChecks({ label, topics, selected, onChange, id }: {
  label: string; topics: TeamLinkSettings['topics']; selected: string[]; onChange: (next: string[]) => void; id: string;
}) {
  return (
    <fieldset className="mt-3">
      <legend className="font-semibold">{label}</legend>
      <div className="mt-1 flex flex-wrap gap-3">
        {topics.filter((t) => !t.hard_private && t.key !== 'general').map((t) => (
          <label key={t.key} className="text-sm">
            <input type="checkbox" id={`${id}-${t.key}`} checked={selected.includes(t.key)}
              onChange={(e) => onChange(e.target.checked ? [...selected, t.key] : selected.filter((k) => k !== t.key))} />{' '}
            {t.label}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

function SettingsTab({ isOwner }: { isOwner: boolean }) {
  const [s, setS] = useState<TeamLinkSettings | null>(null);
  const [recap, setRecap] = useState<TeamLinkIncoming[]>([]);
  const [rulePerson, setRulePerson] = useState('');
  const [ruleTopic, setRuleTopic] = useState('');
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    void teamLink.settings().then(setS).catch((e) => setError(errorText(e)));
    void teamLink.autoRecap().then((r) => setRecap(r.auto_answers)).catch(() => setRecap([]));
  }, []);
  const save = async (fn: () => Promise<TeamLinkSettings>) => {
    setError(null);
    try { setS(await fn()); } catch (e) { setError(errorText(e)); }
  };
  if (!s) return error ? <p role="alert">{error}</p> : <p>Loading…</p>;
  const topicLabel = (key: string | null) => s.topics.find((t) => t.key === key)?.label ?? 'any topic';
  return (
    <div className="space-y-4">
      <section className={card}>
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={s.busy_mode} onChange={(e) => save(() => teamLink.updateSettings({ busy_mode: e.target.checked }))} />
          Busy mode — requests wait until you’re back
        </label>
        <TopicChecks id="private" label="Private topics (Lola never offers these)" topics={s.topics} selected={s.private_topics}
          onChange={(next) => save(() => teamLink.updateSettings({ private_topics: next }))} />
        <TopicChecks id="always-ask" label="Always ask me first" topics={s.topics} selected={s.always_ask_topics}
          onChange={(next) => save(() => teamLink.updateSettings({ always_ask_topics: next }))} />
      </section>
      <section className={card}>
        <h2 className="font-semibold">Automatic answers (off unless you turn them on)</h2>
        {s.auto_answer_enabled ? (
          <button type="button" className={quiet} onClick={() => save(() => teamLink.autoOff('all'))}>Turn off all automatic answers</button>
        ) : (
          <button type="button" className={quiet} onClick={() => save(() => teamLink.updateSettings({ auto_answer_enabled: true }))}>Allow automatic answers</button>
        )}
        <ul className="mt-2 space-y-1 text-sm">
          {s.rules.map((r) => (
            <li key={r.id}>
              {r.requester ?? 'Anyone'} · {topicLabel(r.topic)} · {r.enabled ? 'on' : 'off'}
              {r.enabled && <button type="button" className="ml-2 underline" onClick={() => save(() => teamLink.autoOff('rule', r.id))}>Turn off</button>}
            </li>
          ))}
        </ul>
        <div className="mt-2 flex flex-wrap items-center gap-2 text-sm">
          <select aria-label="Person" value={rulePerson} onChange={(e) => setRulePerson(e.target.value)} className="rounded bg-white p-1">
            <option value="">Anyone</option>
            {s.teammates.map((t) => <option key={t.user_id} value={t.user_id}>{t.display_name} ({t.role_label})</option>)}
          </select>
          <select aria-label="Topic" value={ruleTopic} onChange={(e) => setRuleTopic(e.target.value)} className="rounded bg-white p-1">
            <option value="">Any topic</option>
            {s.topics.filter((t) => !t.hard_private && !s.company.never_auto_topics.includes(t.key)).map((t) =>
              <option key={t.key} value={t.key}>{t.label}</option>)}
          </select>
          <button type="button" className={quiet} disabled={!rulePerson && !ruleTopic}
            onClick={() => save(() => teamLink.addRule(rulePerson || null, ruleTopic || null))}>Answer automatically</button>
        </div>
        <h3 className="mt-4 font-semibold">Today’s automatic answers</h3>
        {recap.length === 0 ? <p className="text-sm text-muted">None in the last 24 hours.</p> : (
          <ul className="text-sm">{recap.map((r) => <li key={r.id}>{r.from.display_name} · {r.topic_label}</li>)}</ul>
        )}
      </section>
      {isOwner && (
        <section className={card}>
          <h2 className="font-semibold">Company limits (owner)</h2>
          <TopicChecks id="never-auto" label="Nobody can auto-answer" topics={s.topics} selected={s.company.never_auto_topics}
            onChange={(next) => save(() => teamLink.updateCompanyPolicy({ never_auto_topics: next }))} />
          <label className="mt-3 flex items-center gap-2 text-sm">
            <input type="checkbox" checked={s.company.escalation_enabled}
              onChange={(e) => save(() => teamLink.updateCompanyPolicy({ escalation_enabled: e.target.checked }))} />
            Tell a manager when an urgent request waits more than {s.company.escalation_after_hours} hours
          </label>
          <select aria-label="Escalation manager" className="mt-2 rounded bg-white p-1 text-sm"
            value={s.company.escalation_user_id ?? ''}
            onChange={(e) => save(() => teamLink.updateCompanyPolicy({ escalation_user_id: e.target.value || null }))}>
            <option value="">No one</option>
            {s.teammates.filter((t) => t.role_label === 'manager' || t.role_label === 'owner').map((t) =>
              <option key={t.user_id} value={t.user_id}>{t.display_name}</option>)}
          </select>
        </section>
      )}
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
    </div>
  );
}

function OwnerTab() {
  const [events, setEvents] = useState<TeamLinkOwnerEvent[] | null>(null);
  useEffect(() => { void teamLink.ownerShared().then((r) => setEvents(r.events)).catch(() => setEvents([])); }, []);
  if (!events) return <p>Loading…</p>;
  return (
    <section className={card}>
      <h2 className="font-semibold">What was shared (no private details)</h2>
      <ul className="mt-2 space-y-1 text-sm">
        {events.map((e) => (
          <li key={e.id}>
            {new Date(e.created_at).toLocaleString()} · {e.shared_by} → {e.shared_with} · {e.topic_label} · {e.event.replace('_', ' ')}
          </li>
        ))}
      </ul>
    </section>
  );
}

export function TeamLink() {
  const { role } = useAuth();
  const isOwner = role === 'owner';
  const [tab, setTab] = useState<Tab>('inbox');
  const tabs: Array<[Tab, string]> = [['inbox', 'Requests for me'], ['sent', 'My asks'], ['settings', 'Settings']];
  if (isOwner) tabs.push(['owner', 'Sharing log']);
  return (
    <div className="h-full overflow-y-auto p-6 text-ink">
      <h1 className="text-2xl font-semibold text-ink">Team Link</h1>
      <p className="mt-1 text-sm text-muted">
        Your Lola never answers a teammate on her own. You see the exact answer and choose Accept, Edit or Decline.
      </p>
      <div role="tablist" className="mt-4 flex gap-2">
        {tabs.map(([key, label]) => (
          <button key={key} type="button" role="tab" aria-selected={tab === key}
            className={tab === key ? primary : quiet} onClick={() => setTab(key)}>{label}</button>
        ))}
      </div>
      <div className="mt-4">
        {tab === 'inbox' && <InboxTab />}
        {tab === 'sent' && <SentTab />}
        {tab === 'settings' && <SettingsTab isOwner={isOwner} />}
        {tab === 'owner' && isOwner && <OwnerTab />}
      </div>
    </div>
  );
}

export default TeamLink;
