import { useCallback, useEffect, useRef, useState } from 'react';
import toast from 'react-hot-toast';
import { api } from '../lib/api';
import { approveWithNotice } from '../lib/approveDraft';
import {
  CATEGORY_LABELS, TRIAGE_LIMIT, communications,
  type AttachmentExtraction, type EmailCategory, type EmailDraftResult, type FieldSource,
  type Followup, type TriagedEmail, type MailCenter, type MailAction, type MailActionUpdate,
} from '../lib/communicationsApi';
import { MeetCalls } from '../components/communications/MeetCalls';

const TABS: Array<EmailCategory | 'all'> = [
  'all', 'order', 'customer_problem', 'shipping_broker', 'compliance', 'supplier_update', 'other',
];

const ROUTE_LABELS: Record<string, string> = {
  cost_check: 'Cost check', order_queue: 'Order queue', receiving: 'Receiving', none: 'Not routed',
};

const PRIORITY_DOT: Record<string, string> = {
  high: 'bg-red-500', medium: 'bg-amber-400', low: 'bg-slate-300',
};

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : 'Something went wrong';
}

function sourceText(src: FieldSource | FieldSource[] | undefined): string {
  if (!src) return '';
  const first = Array.isArray(src) ? src[0] : src;
  if (!first) return '';
  return [first.location, first.excerpt ? `“${first.excerpt}”` : ''].filter(Boolean).join(' — ');
}

function formatValue(value: unknown): string {
  if (Array.isArray(value)) return value.join(', ');
  if (value && typeof value === 'object') {
    return Object.entries(value as Record<string, unknown>).map(([k, v]) => `${k}: ${String(v)}`).join('; ');
  }
  return String(value ?? '');
}

const ITEM_PREVIEW_LIMIT = 200;

/** Every extracted line with its values and source, so the reviewer can check them. */
function ExtractedLines({ ex }: { ex: AttachmentExtraction }) {
  const columns = Array.from(new Set(ex.items.flatMap((item) => Object.keys(item))))
    .filter((key) => key !== 'source');
  const shown = ex.items.slice(0, ITEM_PREVIEW_LIMIT);
  return (
    <div className="mt-2 max-h-72 overflow-auto">
      <table className="w-full text-xs" data-testid="extracted-lines">
        <thead>
          <tr className="text-left text-slate-500">
            {columns.map((col) => <th key={col} className="py-1 pr-2">{col.replace(/_/g, ' ')}</th>)}
            <th className="py-1">source</th>
          </tr>
        </thead>
        <tbody>
          {shown.map((item, i) => (
            <tr key={i} className="border-t border-slate-100">
              {columns.map((col) => <td key={col} className="py-1 pr-2">{formatValue(item[col])}</td>)}
              <td className="py-1 text-slate-400">{sourceText(item.source)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {ex.items.length > shown.length && (
        <p className="mt-1 text-xs text-amber-700">
          Showing the first {shown.length} of {ex.items.length} lines. Open the original file to check the rest before accepting.
        </p>
      )}
    </div>
  );
}

export function ExtractionCard({ ex, onReview }: {
  ex: AttachmentExtraction;
  onReview: (id: string, decision: 'accepted' | 'rejected') => void;
}) {
  return (
    <div className="rounded-lg border border-slate-200 p-3 text-sm" data-testid="extraction">
      <div className="flex items-center justify-between gap-2">
        <div>
          <span className="font-semibold">{ex.filename}</span>{' '}
          <span className="text-slate-500">— {ex.doc_kind.replace(/_/g, ' ')}</span>
        </div>
        <span className="rounded bg-slate-100 px-2 py-0.5 text-xs">Goes to: {ROUTE_LABELS[ex.route_module]}</span>
      </div>
      {Object.keys(ex.fields).length > 0 && (
        <table className="mt-2 w-full text-xs">
          <tbody>
            {Object.entries(ex.fields).map(([name, value]) => (
              <tr key={name} className="border-t border-slate-100">
                <td className="py-1 pr-2 font-medium text-slate-600">{name.replace(/_/g, ' ')}</td>
                <td className="py-1 pr-2">{formatValue(value)}</td>
                <td className="py-1 text-slate-400">{sourceText(ex.provenance[name])}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {ex.items.length > 0 && <ExtractedLines ex={ex} />}
      {ex.warnings.map((w) => (
        <p key={w} className="mt-1 text-xs text-amber-700">⚠ {w}</p>
      ))}
      {ex.status === 'pending_review' ? (
        <div className="mt-2 flex gap-2">
          <button className="rounded bg-emerald-600 px-3 py-1 text-xs text-white" onClick={() => onReview(ex.id, 'accepted')}>
            Looks right — send to {ROUTE_LABELS[ex.route_module]}
          </button>
          <button className="rounded border px-3 py-1 text-xs" onClick={() => onReview(ex.id, 'rejected')}>Reject</button>
        </div>
      ) : (
        <p className="mt-2 text-xs text-slate-500">Reviewed: {ex.status}</p>
      )}
    </div>
  );
}

function DraftEditor({ draft, onDone }: { draft: EmailDraftResult; onDone: () => void }) {
  const [to, setTo] = useState(draft.content.to);
  const [subject, setSubject] = useState(draft.content.subject);
  const [body, setBody] = useState(draft.content.body);
  const [busy, setBusy] = useState(false);
  const edited = to !== draft.content.to || subject !== draft.content.subject || body !== draft.content.body;

  async function approve() {
    setBusy(true);
    try {
      const request = edited ? { edited_content: { ...draft.content, to, subject, body, generated_by: 'user' } } : {};
      if (await approveWithNotice(draft.draft_id, { ...draft.content }, request) === null) return;
      onDone();
    } catch (err) {
      toast.error(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  async function reject() {
    setBusy(true);
    try {
      await api.actions.reject(draft.draft_id, 'Rejected from email inbox');
      toast('Draft rejected; nothing was sent.');
      onDone();
    } catch (err) {
      toast.error(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mt-3 space-y-2 rounded-lg border border-blue-200 bg-blue-50/40 p-3 text-sm" data-testid="draft-editor">
      <p className="text-xs text-slate-600">
        Draft ({draft.content.language === 'es' ? 'Spanish' : 'English'}, written by {draft.content.generated_by}).
        Nothing is sent until you approve it.
      </p>
      <label className="block text-xs">To
        <input aria-label="To" className="mt-1 w-full rounded border px-2 py-1" value={to} onChange={(e) => setTo(e.target.value)} />
      </label>
      <label className="block text-xs">Subject
        <input aria-label="Subject" className="mt-1 w-full rounded border px-2 py-1" value={subject} onChange={(e) => setSubject(e.target.value)} />
      </label>
      <label className="block text-xs">Message
        <textarea aria-label="Message" className="mt-1 h-40 w-full rounded border px-2 py-1" value={body} onChange={(e) => setBody(e.target.value)} />
      </label>
      <div className="flex gap-2">
        <button disabled={busy} className="rounded bg-emerald-600 px-3 py-1 text-white disabled:opacity-50" onClick={approve}>
          {edited ? 'Save edits, approve & send' : 'Approve & send'}
        </button>
        <button disabled={busy} className="rounded border px-3 py-1" onClick={reject}>Reject</button>
      </div>
    </div>
  );
}

function EmailDetail({ email, onChanged, action, preview }: {
  email: TriagedEmail; onChanged: () => void; action?: MailAction; preview?: string | null;
}) {
  const sent = email.direction === 'sent';
  const recipient = sent ? email.recipient_email : email.from_email;
  const [suggestion, setSuggestion] = useState(preview ?? '');
  const [language, setLanguage] = useState<'en' | 'es'>(email.language === 'es' ? 'es' : 'en');
  const [note, setNote] = useState('');
  const [draft, setDraft] = useState<EmailDraftResult | null>(null);
  const [extractions, setExtractions] = useState<AttachmentExtraction[]>([]);
  const [busy, setBusy] = useState(false);

  const loadExtractions = useCallback(async () => {
    try {
      const res = await communications.extractions(email.id);
      setExtractions(res.items);
    } catch {
      setExtractions([]);
    }
  }, [email.id]);

  useEffect(() => {
    setDraft(null);
    setLanguage(email.language === 'es' ? 'es' : 'en');
    void loadExtractions();
  }, [email.id, email.language, loadExtractions]);

  async function makeDraft() {
    setBusy(true);
    try {
      if (!recipient) return;
      const subject = /^re:/i.test(email.subject) ? email.subject : `Re: ${email.subject}`;
      if (suggestion.trim()) {
        setDraft(sent
          ? await communications.draftWritten({ to: recipient, subject, body: suggestion, language })
          : await communications.draftReply(email.id, language, '', suggestion));
      } else if (sent) {
        setDraft(await communications.draftNew({ to: recipient, subject, purpose: note, language }));
      } else {
        setDraft(await communications.draftReply(email.id, language, note));
      }
    } catch (err) {
      toast.error(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  async function setStatus(status: 'done' | 'dismissed') {
    try {
      await communications.updateTriage(email.id, { status });
      onChanged();
    } catch (err) {
      toast.error(errorText(err));
    }
  }

  async function recategorize(category: EmailCategory) {
    try {
      await communications.updateTriage(email.id, { category, remember_sender: true });
      toast.success('Category saved. Future emails from this sender will follow it.');
      onChanged();
    } catch (err) {
      toast.error(errorText(err));
    }
  }

  async function upload(file: File) {
    try {
      const ex = await communications.extract(file, email.id);
      setExtractions((prev) => [ex, ...prev]);
    } catch (err) {
      toast.error(errorText(err));
    }
  }

  async function review(id: string, decision: 'accepted' | 'rejected') {
    try {
      await communications.reviewExtraction(id, decision);
      await loadExtractions();
    } catch (err) {
      toast.error(errorText(err));
    }
  }

  return (
    <div className="space-y-3 p-4" data-testid="email-detail">
      <div>
        <h2 className="text-lg font-semibold text-slate-900">{email.subject || '(no subject)'}</h2>
        <p className="text-sm text-slate-500">{sent ? `To ${recipient || 'unknown recipient'}` : email.from_name ? `${email.from_name} <${email.from_email}>` : email.from_email}</p>
      </div>
      <p className="whitespace-pre-wrap rounded bg-slate-50 p-3 text-sm text-slate-700">{email.snippet}</p>

      {!action && <div className="rounded-lg border border-emerald-200 bg-emerald-50 p-3">
        <p className="text-xs font-medium uppercase text-emerald-700">Suggested next step</p>
        <p className="text-sm font-semibold text-emerald-900" data-testid="suggested-action">{email.suggested_action.label}</p>
        <p className="mt-1 text-xs text-emerald-800">
          Sorted as {CATEGORY_LABELS[email.category]} ({Math.round(Number(email.confidence) * 100)}% sure, by {email.method.replace(/_/g, ' ')})
          {email.signals.length > 0 && ` — ${email.signals.slice(0, 3).join(', ')}`}
        </p>
      </div>}

      {preview && <label className="block text-sm">Suggested reply · review before creating a draft
        <textarea aria-label="Suggested reply" className="mt-1 h-28 w-full rounded border p-2" value={suggestion}
          onChange={e => setSuggestion(e.target.value)} />
      </label>}
      {!recipient && <p className="text-sm text-amber-700">No verified reply address available.</p>}
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <select aria-label="Reply language" className="rounded border px-2 py-1" value={language}
          onChange={(e) => setLanguage(e.target.value as 'en' | 'es')}>
          <option value="en">English</option>
          <option value="es">Español</option>
        </select>
        {!suggestion.trim() && <input aria-label="Note for Lola" className="min-w-[12rem] flex-1 rounded border px-2 py-1"
          placeholder={sent ? 'What should your follow-up say?' : 'Optional: what should the reply say?'}
          value={note} onChange={(e) => setNote(e.target.value)} />}
        <button disabled={busy || !recipient || (sent && !suggestion.trim() && !note.trim())} className="rounded bg-blue-600 px-3 py-1 text-white disabled:opacity-50" onClick={makeDraft}>
          {suggestion.trim() ? 'Create draft for approval' : sent ? 'Draft follow-up' : 'Draft reply'}
        </button>
      </div>
      {draft && <DraftEditor key={draft.draft_id} draft={draft} onDone={() => setDraft(null)} />}

      {!action && <div className="flex flex-wrap items-center gap-2 text-sm">
        <button className="rounded border px-3 py-1" onClick={() => setStatus('done')}>Mark done</button>
        <button className="rounded border px-3 py-1" onClick={() => setStatus('dismissed')}>Not important</button>
        <select aria-label="Change category" className="rounded border px-2 py-1" value={email.category}
          onChange={(e) => recategorize(e.target.value as EmailCategory)}>
          {(Object.keys(CATEGORY_LABELS) as EmailCategory[]).map((c) => (
            <option key={c} value={c}>{CATEGORY_LABELS[c]}</option>
          ))}
        </select>
      </div>}

      <div className="space-y-2">
        <p className="text-sm font-semibold">Attachments</p>
        {email.attachment_names.length > 0 && (
          <p className="text-xs text-slate-500">On this email: {email.attachment_names.join(', ')}</p>
        )}
        <label className="block text-xs text-slate-600">
          Read an invoice, packing list, bill of lading, price list or depletion report (PDF, Excel, CSV)
          <input aria-label="Upload attachment" type="file" accept=".pdf,.xlsx,.xls,.csv,.txt" className="mt-1 block text-xs"
            onChange={(e) => { const f = e.target.files?.[0]; if (f) void upload(f); e.target.value = ''; }} />
        </label>
        {extractions.map((ex) => <ExtractionCard key={ex.id} ex={ex} onReview={review} />)}
      </div>
    </div>
  );
}

function MeetingNotesPanel() {
  const [notes, setNotes] = useState('');
  const [title, setTitle] = useState('');
  const [items, setItems] = useState<Followup[]>([]);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setItems((await communications.followups()).items);
    } catch (err) {
      toast.error(errorText(err));
    }
  }, []);
  useEffect(() => { void load(); }, [load]);

  async function extract() {
    setBusy(true);
    try {
      const res = await communications.meetingNotes(notes, title);
      toast.success(res.created ? `Found ${res.created} follow-up(s)` : 'No follow-ups found in these notes');
      setNotes('');
      await load();
    } catch (err) {
      toast.error(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  async function finish(id: string) {
    try {
      await communications.updateFollowup(id, 'done');
      await load();
    } catch (err) {
      toast.error(errorText(err));
    }
  }

  return (
    <div className="space-y-3 overflow-y-auto p-4" data-testid="meeting-notes">
      <MeetCalls onTasksSaved={load} renderDraft={(draft, onDone) => <DraftEditor draft={draft} onDone={onDone} />} />
      <input aria-label="Meeting title" className="w-full rounded border px-2 py-1 text-sm" placeholder="Meeting name"
        value={title} onChange={(e) => setTitle(e.target.value)} />
      <textarea aria-label="Meeting notes" className="h-40 w-full rounded border px-2 py-1 text-sm"
        placeholder="Paste meeting notes. Lines like “Action: Maria to send the price list by Friday” become follow-ups."
        value={notes} onChange={(e) => setNotes(e.target.value)} />
      <button disabled={busy || notes.trim().length < 4} className="rounded bg-blue-600 px-3 py-1 text-sm text-white disabled:opacity-50" onClick={extract}>
        Find follow-ups
      </button>
      <ul className="divide-y rounded border text-sm">
        {items.length === 0 && <li className="p-3 text-slate-500">No open follow-ups.</li>}
        {items.map((f) => (
          <li key={f.id} className="flex items-start justify-between gap-2 p-3" data-testid="followup">
            <div>
              <p className="font-medium">{f.title}</p>
              <p className="text-xs text-slate-500">
                {f.owner_name ? `Owner: ${f.owner_name}` : 'No owner named'} · {f.due_date ? `Due ${f.due_date}` : 'No due date'}
                {f.provenance.line ? ` · from line ${f.provenance.line}` : ''}
              </p>
            </div>
            <button className="rounded border px-2 py-0.5 text-xs" onClick={() => finish(f.id)}>Done</button>
          </li>
        ))}
      </ul>
    </div>
  );
}

const workspaces: Record<string, [string, string]> = {
  billback: ['/bill-backs', 'Review supplier claims'], pricing: ['/pricing', 'Check pricing'],
  payment: ['/finance', 'Check receivables'], document: ['/finance', 'Open finance'],
  opportunity: ['/sales-desk', 'Open Sales Desk'], order: ['/inventory', 'Check inventory'],
  service: ['/accounts', 'Review accounts'], logistics: ['/logistics', 'Check shipments'],
  compliance: ['/compliance', 'Check compliance'],
};

const centerViews: Record<string, string> = {
  attention: 'Needs attention', money: 'Money at stake', opportunities: 'Opportunities',
  waiting: 'Waiting', team: 'Assigned', snoozed: 'Snoozed', closed: 'Closed',
};

function easternDate() {
  return new Intl.DateTimeFormat('sv-SE', {
    timeZone: 'America/New_York', year: 'numeric', month: '2-digit', day: '2-digit',
  }).format(new Date());
}

function inView(item: MailAction, filter: string, today: string) {
  if (item.status !== 'open') return filter === 'closed';
  if (item.snooze_until && item.snooze_until > today) return filter === 'snoozed';
  switch (filter) {
    case 'money': return ['payment', 'pricing', 'billback', 'risk'].includes(item.kind);
    case 'opportunities': return ['opportunity', 'order'].includes(item.kind);
    case 'waiting': return item.title !== 'Review reply' && ['waiting', 'commitment'].includes(item.kind);
    case 'team': return Boolean(item.assigned_to);
    default: return filter === 'attention';
  }
}

function CenterSettings({ data, save }: {
  data: MailCenter;
  save: (settings: { monitoring: boolean; level: number }) => void;
}) {
  const [monitoring, setMonitoring] = useState(data.monitoring);
  const [level, setLevel] = useState(data.level);
  return (
    <details className="text-sm">
      <summary className="cursor-pointer text-blue-700">Monitoring settings</summary>
      <div className="mt-2 flex flex-wrap items-center gap-3">
        <label><input type="checkbox" checked={monitoring}
          onChange={(e) => setMonitoring(e.target.checked)} /> Check mailbox automatically</label>
        <select aria-label="Lola assistance level" className="rounded border px-2 py-1"
          value={level} onChange={(e) => setLevel(Number(e.target.value))}>
          <option value={1}>Observe · identify actions</option>
          <option value={2}>Prepare · suggest replies</option>
          <option value={3}>Coordinate · enable delegation</option>
          <option value={4}>Execute · assign new high-priority actions to me during monitoring</option>
        </select>
        <button className="rounded bg-blue-600 px-3 py-1 text-white" onClick={() => save({ monitoring, level })}>
          Save settings
        </button>
      </div>
      <p className="mt-2 text-xs text-slate-600">Monitoring reads inbox and sent mail every 10 minutes, including supported attachments. Owners and managers can review results. Sending still requires approval. Dates use Eastern time.</p>
    </details>
  );
}

function ActionCenter({ revision }: { revision: number }) {
  const [data, setData] = useState<MailCenter | null>(null);
  const [failure, setFailure] = useState('');
  const [busy, setBusy] = useState(false);
  const [filter, setFilter] = useState('attention');
  const [department, setDepartment] = useState('');
  const [query, setQuery] = useState('');
  const [contact, setContact] = useState('');
  const [review, setReview] = useState('');
  const request = useRef(0);
  const load = useCallback(async () => {
    const token = ++request.current;
    try {
      const response = await communications.center();
      if (token !== request.current) return;
      setData(response);
      setFailure('');
    } catch (err) {
      if (token === request.current) setFailure(errorText(err));
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => { if (!document.hidden) void load(); }, 60000);
    return () => { window.clearInterval(timer); request.current++; };
  }, [load, revision]);

  async function save(write: () => Promise<unknown>) {
    setBusy(true);
    try {
      await write();
      await load();
    } catch (err) {
      toast.error(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  if (failure) return (
    <div role="alert" className="p-4 text-sm text-red-700">
      Cannot refresh actions. {failure}
      <button onClick={() => void load()} className="ml-3 underline">Try again</button>
    </div>
  );
  if (!data) return <p role="status" className="p-4 text-sm">Loading actions…</p>;
  const today = easternDate();
  const search = query.trim().toLowerCase();
  const address = (source: TriagedEmail) =>
    (source.direction === 'sent' ? source.recipient_email : source.from_email)?.trim().toLowerCase();
  const filtered = data.items.filter((item) => {
    if (contact && address(item.source) !== contact) return false;
    const { subject, from_email, from_name, recipient_email } = item.source;
    return (!department || department === item.department) &&
      [subject, from_email, from_name, recipient_email, item.title, item.kind, item.evidence]
        .join(' ').toLowerCase().includes(search);
  });
  const items = filtered.filter(item => inView(item, filter, today));
  const departments = Array.from(new Set(data.items.map(i => i.department).concat(department))).filter(Boolean);
  return (
    <div className="min-h-0 flex-1 overflow-y-auto bg-slate-50">
      <fieldset disabled={busy} className="mx-auto min-w-0 max-w-5xl space-y-4 p-4">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div>
            <h2 className="text-lg font-semibold text-slate-900">Lola’s email actions</h2>
            <p className="text-xs text-slate-600">
              Monitoring {data.monitoring ? 'enabled' : 'off'} · {data.last_sync
                ? `Last check ${new Date(data.last_sync).toLocaleString()}` : 'No successful check recorded'}
            </p>
          </div>
          {data.can_manage && <CenterSettings key={`${data.level}-${data.monitoring}`} data={data}
            save={settings => void save(() => communications.setMonitoring(settings))} />}
        </div>
        {data.last_error && <p role="alert" className="rounded bg-amber-50 p-3 text-sm text-amber-900">
          Mailbox check failed. Results may be incomplete. {data.last_error}
        </p>}
        <div className="rounded-xl border border-line bg-white p-4 text-ink">
          <div className="grid gap-4 sm:grid-cols-2">
            {Object.entries({ 'This month': ['detected', 'completed', 'dismissed'],
              'Open now': ['overdue', 'waiting', 'assigned'] }).map(([label, metrics]) => (
              <div key={label}>
                <h3 className="text-xs font-semibold uppercase tracking-wide text-muted">{label}</h3>
                <dl className="mt-2 grid grid-cols-3 gap-2">
                  {metrics.map(metric => (
                    <div key={metric} className="flex flex-col-reverse">
                      <dt className="text-xs capitalize text-muted">{metric}</dt>
                      <dd className="text-xl font-semibold tabular-nums">{data.impact[metric]?.toLocaleString() ?? '—'}</dd>
                    </div>
                  ))}
                </dl>
              </div>
            ))}
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <input type="search" aria-label="Search email actions" placeholder="Search by account, subject or evidence"
            className="min-w-0 flex-1 rounded-lg border px-3 py-2 text-sm" value={query} onChange={e => setQuery(e.target.value)} />
          <select aria-label="Department" className="max-w-full rounded-lg border px-3 text-sm"
            value={department} onChange={e => setDepartment(e.target.value)}>
            <option value="">All departments</option>
            {departments.map(d => <option key={d} value={d}>{d}</option>)}
          </select>
        </div>
        <div className="flex flex-wrap gap-2">
          {contact && <button className="break-all rounded border bg-blue-50 px-3 py-1 text-xs"
            onClick={() => setContact('')}>Clear contact · {contact} ×</button>}
          {Object.entries(centerViews).map(([key, label]) => (
            <button key={key} aria-pressed={filter === key} onClick={() => setFilter(key)}
              className={`rounded-full border px-3 py-1 text-xs ${filter === key ? 'bg-slate-900 text-white' : 'bg-white'}`}>
              {label} ({filtered.filter(i => inView(i, key, today)).length})
            </button>
          ))}
        </div>
        {!items.length && <p className="p-4 text-center text-sm text-slate-600">No actions in this view.</p>}
        {items.map(item => {
          const update = (patch: MailActionUpdate) => void save(() => communications.updateAction(item.id, patch));
          const open = item.status === 'open';
          const high = open && (item.priority === 'high' || (item.due_date && item.due_date < today));
          const snoozed = item.snooze_until && item.snooze_until > today;
          const owner = data.members.find(m => m.id === item.assigned_to);
          return (
            <article className="break-words rounded-xl border bg-white p-4 text-sm" key={item.id} data-testid="mail-action">
              <div className="flex flex-wrap items-center gap-2 text-xs text-slate-600">
                {high && <span className="rounded bg-red-50 px-2 py-1 font-semibold text-red-700">High priority</span>}
                <span className="capitalize">{item.department} · {item.kind.replace(/_/g, ' ')}</span>
                {item.due_date && <span>Due {item.due_date}</span>}
                {snoozed && open && <span>Returns {item.snooze_until}</span>}
                {!open && <span className="capitalize">{item.status}</span>}
                {item.assigned_to && <span>Assigned to {owner?.name ?? 'team member'}</span>}
                {item.amount != null && <span className="ml-auto">Referenced amount · {Number(item.amount).toLocaleString('en-US', {
                  maximumFractionDigits: 2,
                })}</span>}
              </div>
              <h3 className="mt-2 font-semibold text-slate-900">{item.title}</h3>
              <p className="text-xs text-slate-500">{item.source.direction === 'sent'
                ? `To ${item.source.recipient_email || 'unknown recipient'}` : item.source.from_email} · {item.source.subject}</p>
              <p className="my-2 text-slate-800">{item.next_action}</p>
              {item.evidence && <p className="border-l-2 pl-3 text-xs text-slate-600">{item.evidence}</p>}
              <div className="mt-3 flex flex-wrap items-center gap-2 text-xs">
                <button aria-expanded={review === item.id} onClick={() => setReview(review === item.id ? '' : item.id)}
                  className="rounded bg-blue-600 px-3 py-2 text-white">
                  {review === item.id ? 'Close review' : item.preview && data.level >= 2 ? 'Review suggested reply' : 'Review email'}
                </button>
                {workspaces[item.kind] && <a className="rounded border px-3 py-2" href={workspaces[item.kind][0]}>
                  {workspaces[item.kind][1]}
                </a>}
                {address(item.source) && !contact && <button className="rounded border px-3 py-2"
                  onClick={() => { setContact(address(item.source) ?? ''); setDepartment(''); setQuery(''); }}>
                  Filter by contact
                </button>}
                {open ? <>
                  <button className="rounded border px-3 py-2" onClick={() => update({ status: 'done' })}>Complete</button>
                  {data.level >= 3 && <select aria-label="Delegate" value={item.assigned_to ?? ''}
                    className="max-w-full rounded border px-2 py-2" onChange={e => update({ assigned_to: e.target.value || null })}>
                    <option value="">Unassigned</option>
                    {item.assigned_to && !owner && <option value={item.assigned_to}>Assigned team member</option>}
                    {data.members.map(member => <option key={member.id} value={member.id}>{member.name}</option>)}
                  </select>}
                  {snoozed ? <button className="rounded border px-3 py-2" onClick={() => update({ snooze_until: null })}>Unsnooze</button>
                    : <form className="flex flex-wrap items-center gap-2" onSubmit={e => {
                      e.preventDefault();
                      const date = String(new FormData(e.currentTarget).get('date'));
                      if (date > today) update({ snooze_until: date });
                      else toast.error('Choose a future date.');
                    }}>
                      <input type="date" name="date" required min={today} aria-label="Snooze until (Eastern time)" className="rounded border p-1" />
                      <button className="rounded border px-3 py-2">Snooze</button>
                    </form>}
                  <button className="px-2 py-2 text-slate-600" onClick={() => update({ status: 'dismissed' })}>Dismiss</button>
                </> : <button className="rounded border px-3 py-2" onClick={() => update({ status: 'open', snooze_until: null })}>Reopen</button>}
              </div>
              {review === item.id && <EmailDetail key={item.triage_id} email={item.source} action={item}
                preview={open && data.level >= 2 ? item.preview : null} onChanged={() => void load()} />}
            </article>
          );
        })}
      </fieldset>
    </div>
  );
}

export default function EmailInbox() {
  const [revision, setRevision] = useState(0);
  const [view, setView] = useState<'email' | 'notes' | 'center'>(
    // Google sends people back here after they connect Google Meet.
    () => (new URLSearchParams(window.location.search).has('meet') ? 'notes' : 'center'));
  const [tab, setTab] = useState<EmailCategory | 'all'>('all');
  const [items, setItems] = useState<TriagedEmail[]>([]);
  const [counts, setCounts] = useState<Record<string, number>>({});
  const [other, setOther] = useState(0);
  const [selected, setSelected] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [syncing, setSyncing] = useState(false);

  const load = useCallback(async () => {
    try {
      const res = await communications.triage(tab);
      setItems(res.items);
      if (tab === 'all') setCounts(res.counts);
      setOther(res.other ?? 0);
      setLoadError(null);
    } catch (err) {
      setLoadError(errorText(err));
    }
  }, [tab]);

  useEffect(() => { if (view === 'email') void load(); }, [load, view]);

  async function sync() {
    setSyncing(true);
    try {
      const res = await communications.sync();
      toast.success(`Checked ${res.provider === 'gmail' ? 'Gmail' : 'Outlook'}: ${res.created} new email(s) sorted${res.more_may_remain ? '. More are waiting: check again.' : ''}`);
      if (view === 'email') await load();
      setRevision(n => n + 1);
    } catch (err) {
      toast.error(errorText(err));
    } finally {
      setSyncing(false);
    }
  }

  const current = items.find((i) => i.id === selected) ?? null;
  const otherCount = other >= TRIAGE_LIMIT ? `${TRIAGE_LIMIT}+` : String(other);

  return (
    <div className="flex h-full flex-col">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b px-4 py-3">
        <div className="flex flex-wrap gap-2">
          <button className={`rounded px-3 py-1 text-sm ${view === 'center' ? 'bg-slate-900 text-white' : 'border'}`} onClick={() => setView('center')}>Action Center</button>
          <button className={`rounded px-3 py-1 text-sm ${view === 'email' ? 'bg-slate-900 text-white' : 'border'}`} onClick={() => setView('email')}>Email</button>
          <button className={`rounded px-3 py-1 text-sm ${view === 'notes' ? 'bg-slate-900 text-white' : 'border'}`} onClick={() => setView('notes')}>Meeting notes</button>
        </div>
        {view !== 'notes' && (
          <button disabled={syncing} className="rounded bg-blue-600 px-3 py-1 text-sm text-white disabled:opacity-50" onClick={sync}>
            {syncing ? 'Checking…' : 'Check mailbox'}
          </button>
        )}
      </div>

      {view === 'notes' ? <MeetingNotesPanel /> : view === 'center' ? <ActionCenter revision={revision} /> : (
        <>
          <div className="flex flex-wrap gap-1 border-b px-4 py-2" role="tablist">
            {TABS.map((t) => (
              <button key={t} role="tab" aria-selected={tab === t}
                className={`rounded-full px-3 py-1 text-xs ${tab === t ? 'bg-blue-600 text-white' : 'bg-slate-100 text-slate-700'}`}
                onClick={() => { setTab(t); setSelected(null); }}>
                {t === 'all' ? 'Needs attention' : CATEGORY_LABELS[t]}
                {t === 'other' ? (other ? ` (${otherCount})` : '') : t !== 'all' && counts[t] ? ` (${counts[t]})` : ''}
              </button>
            ))}
          </div>
          {loadError && <p className="p-4 text-sm text-red-600" role="alert">Could not load email: {loadError}</p>}
          <div className="grid min-h-0 flex-1 grid-cols-1 md:grid-cols-[22rem_1fr]">
            <ul className="overflow-y-auto border-r">
              {!loadError && items.length === 0 && (
                <li className="p-4 text-sm text-slate-500">
                  <p>Nothing needs your attention here.</p>
                  {tab === 'all' && other > 0 && (
                    <button className="mt-2 text-blue-600 underline" onClick={() => setTab('other')}>
                      {other === 1 ? 'See 1 other email' : `See ${otherCount} other emails`}
                    </button>
                  )}
                </li>
              )}
              {items.map((e) => (
                <li key={e.id}>
                  <button data-testid="email-row" onClick={() => setSelected(e.id)}
                    className={`w-full border-b px-4 py-3 text-left ${selected === e.id ? 'bg-blue-50' : 'hover:bg-slate-50'}`}>
                    <div className="flex items-center gap-2">
                      <span className={`h-2 w-2 rounded-full ${PRIORITY_DOT[e.priority]}`} />
                      <span className="truncate text-sm font-semibold">{e.direction === 'sent' ? `To ${e.recipient_email || 'unknown recipient'}` : e.from_name || e.from_email}</span>
                      <span className="ml-auto rounded bg-slate-100 px-1.5 text-[10px] uppercase text-slate-600">{e.provider}</span>
                    </div>
                    <p className="truncate text-xs text-slate-600">{e.subject}</p>
                    <p className="truncate text-xs text-emerald-700">→ {e.suggested_action.label}</p>
                  </button>
                </li>
              ))}
            </ul>
            <div className="overflow-y-auto">
              {current ? <EmailDetail email={current} onChanged={() => { setSelected(null); void load(); }} />
                : <p className="p-6 text-sm text-slate-500">Pick an email to see the suggested next step.</p>}
            </div>
          </div>
        </>
      )}
    </div>
  );
}
