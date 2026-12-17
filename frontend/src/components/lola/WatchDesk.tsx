import { useCallback, useEffect, useRef, useState, type FormEvent } from 'react';
import { api } from '../../lib/api';
import './watch-desk.css';

const base = '/api/lola/watches';
const labels = {
  notices: 'State notices', market: 'Brand news', pricing: 'Supplier pricing', inventory: 'Inventory risks',
};
const coverage = {
  NJ: 'New Jersey ABC advisories and price lists. You can also check a working copy of a price file.',
  NY: 'New York State Liquor Authority guidance.',
  FL: 'Florida ABT news and notices.',
};
type Plan = {
  goal: string; state: keyof typeof coverage | ''; topic: keyof typeof labels;
  focus: string; hour: number; until: string | null;
};
type Quote = {
  cost: string; transfer: string; delivery: string; shelf: string; bottles: number;
  margin: string; retail_margin: string;
};
type Item = {
  key: string; title: string; body: string; source: string; url: string; evidence: string; kind: string;
  version: string; created_at: string; status: 'open' | 'later' | 'dismissed' | 'resolved';
  rating: number; urgent: boolean; review_only?: boolean; cleared: boolean; draft: string | null; previous_draft: string | null;
  until: string | null;
};
type Watch = {
  id: string; revision: number; plan: Plan; paused: boolean; stopped: boolean; due_at: string;
  sources: string[];
  data: {
    checked_at: string | null; items: Item[]; coverage: Record<string, {status: string; success: string | null}>;
    history: {event: string; at: string}[];
    quote: {inputs: Quote; as_of: string; result: string; conflict: boolean} | null;
    file: {as_of: string; count: number; review: boolean; cells: string[]} | null;
  };
};
type Inbox = {
  watches: Watch[]; briefing: {watch_id: string; key: string}[]; extra: number; as_of: string;
};
type Command = (watch: Watch, path: string, payload: Record<string, unknown> | FormData) => Promise<boolean>;
const blank: Plan = { goal: '', state: '', topic: 'notices', focus: '', hour: 8, until: null };
const when = (date: string) => new Date(date).toLocaleString('en-US', {
  month: 'short', day: 'numeric', timeZone: 'America/New_York', hour: 'numeric', minute: '2-digit',
});
const message = (e: unknown) => e instanceof Error ? e.message : 'Unable to verify this change. Refresh and try again.';

export function isWatchRequest(text: string) {
  return /^(?:lola[,.]?\s+)?(?:please\s+)?(?:watch|monitor|keep (?:an eye on|track of)|track|follow up on|vigila|monitorea|mantén un ojo en|avísame|\/watch)\s+/i.test(text.trim());
}

function PlanEditor({ initial, editing, preview, submit, cancel }: {
  initial: Plan; editing: boolean; preview: (goal: string) => void;
  submit: (plan: Plan) => void; cancel: () => void;
}) {
  const [plan, set] = useState(initial);
  const needsFocus = plan.topic === 'market' || plan.topic === 'pricing';
  return <form className="lw-editor" onSubmit={e => { e.preventDefault(); submit(plan); }}>
    <label>What should I watch?
      <textarea required minLength={4} maxLength={500} rows={2} value={plan.goal}
        placeholder={'Watch NJ rules for "Ta’mo en Alta" at 8 AM'}
        onChange={e => set({ ...plan, goal: e.target.value })} />
    </label>
    {!editing && <button type="button" onClick={() => preview(plan.goal)} disabled={plan.goal.trim().length < 4}>
      Suggest settings from this request
    </button>}
    <div className="lw-grid">
      <label>Check
        <select value={plan.topic} disabled={editing}
          onChange={e => set({ ...plan, topic: e.target.value as Plan['topic'] })}>
          {Object.entries(labels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
      </label>
      <label>State
        <select value={plan.state} required disabled={editing}
          onChange={e => set({ ...plan, state: e.target.value as Plan['state'] })}>
          <option value="">Choose one</option>
          <option value="NJ">New Jersey</option><option value="NY">New York</option><option value="FL">Florida</option>
        </select>
      </label>
      <label>{plan.topic === 'market' ? 'Headline phrase' : 'Brand or product'}{!needsFocus && ' (optional)'}
        <input required={needsFocus} minLength={2} maxLength={100} disabled={editing} value={plan.focus}
          onChange={e => set({ ...plan, focus: e.target.value })} />
      </label>
      <label>Briefing time (Eastern)
        <select value={plan.hour} onChange={e => set({ ...plan, hour: Number(e.target.value) })}>
          {Array.from({ length: 24 }, (_, h) => <option key={h} value={h}>{h % 12 || 12} {h < 12 ? 'AM' : 'PM'}</option>)}
        </select>
      </label>
      <label>Last day (optional)
        <input type="date" value={plan.until ?? ''} onChange={e => set({ ...plan, until: e.target.value || null })} />
      </label>
    </div>
    <p>{plan.topic === 'notices' ? (plan.state ? coverage[plan.state] : 'One state per watch.') :
      plan.topic === 'market' ? 'Beverage Industry product headlines matching this phrase. Local distribution needs verification.' :
      plan.topic === 'inventory' ? 'Company inventory alerts from the latest dashboard snapshot. The state is for context only.' :
      'I’ll check the costs you enter against your margin targets whenever you update the quote.'}</p>
    {plan.topic === 'notices' && plan.focus && <p>Brand matches and broad industry changes go in your briefing. Other notices stay under the watch.</p>}
    {plan.topic === 'pricing' && <p>I’ll also flag a week-old quote for review if the numbers still meet your targets.</p>}
    <p>Private to you. In-app only. Drafts stay here. The settings above define which checks run.</p>
    <div className="lw-row"><button className="lw-primary">{editing ? 'Save changes' : 'Confirm watch'}</button>
      <button type="button" onClick={cancel}>Cancel</button></div>
  </form>;
}

function QuoteEditor({ watch, command }: {watch: Watch; command: Command}) {
  const saved = watch.data.quote;
  const fields: [keyof Quote, string][] = [['cost', 'Supplier / case ($)'], ['transfer', 'Transfer / case ($)'],
    ['delivery', 'Delivery / case ($)'], ['bottles', 'Units / case'], ['shelf', 'Shelf / unit ($)'],
    ['margin', 'Target gross margin (%)'], ['retail_margin', 'Store minimum (%)']];
  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const inputs = new FormData(event.currentTarget);
    void command(watch, 'quote', { quote: { ...Object.fromEntries(inputs), bottles: Number(inputs.get('bottles')) } });
  };
  return <form onSubmit={submit} className="lw-editor">
    <div className="lw-grid">{fields.map(([key, label]) =>
      <label key={key}>{label}<input required name={key} type="number" min={key === 'bottles' ? 1 : 0}
        max={key === 'bottles' ? 1000 : key.includes('margin') ? 99.99 : 9999999.99}
        step={key === 'bottles' ? '1' : '0.01'} defaultValue={saved?.inputs[key] ?? ''} /></label>)}</div>
    <button className="lw-primary">Check quote</button>
    {saved && <p>{when(saved.as_of)} ET · {saved.result} {saved.conflict ? 'Review case cost.' : 'The figures meet the entered targets.'}</p>}
  </form>;
}

function Finding({ watch, item, command }: {watch: Watch; item: Item; command: Command}) {
  const [text, setText] = useState<string | null>(null);
  const [editingRevision, setRevision] = useState<number | null>(null);
  const send = (action: string, content?: string) => command(
    action === 'save' && editingRevision ? { ...watch, revision: editingRevision } : watch,
    'decide', { key: item.key, action, content });
  const open = item.status === 'open';
  const title = item.kind === 'price' ? 'Draft email' : 'Prepare checklist';
  return <article className="lw-finding">
    <small>{item.urgent && 'Urgent · '}{watch.plan.state} · {labels[watch.plan.topic]} · {when(item.created_at)} ET</small>
    <h4>{item.title}</h4>
    {item.review_only && !item.rating && !item.draft && <small>For review · no direct match to your focus</small>}
    <p>{item.body}</p>
    {item.url && item.url.startsWith('https://') ?
      <a href={item.url} target="_blank" rel="noopener noreferrer">{item.source} ↗</a> : <small>{item.source}</small>}
    <details><summary>More evidence</summary><p>{item.evidence}</p><p>Goal · {watch.plan.goal}</p>
      {item.previous_draft && <pre>Previous draft · review before reuse{'\n'}{item.previous_draft}</pre>}
    </details>
    {item.draft && (open && !watch.paused && !watch.stopped ? <>
      <label>Private draft · nothing sent<textarea value={text ?? item.draft} rows={5} maxLength={3000}
        onChange={e => { setText(e.target.value); setRevision(r => r ?? watch.revision); }} /></label>
      <div className="lw-row">
        <button disabled={!text?.trim()} onClick={async () => {
          if (text && await send('save', text)) { setText(null); setRevision(null); }
        }}>Save draft</button>
        {text != null && <button onClick={() => { setText(null); setRevision(null); }}>Discard edits</button>}
      </div>
    </> : <pre>{item.draft}</pre>)}
    {!open && <p>{item.cleared ? 'Check cleared' : item.status === 'later' && item.until ?
      'Revisit ' + when(item.until) + ' ET' : item.status}</p>}
    {!watch.paused && !watch.stopped && <div className="lw-row">
      {open ? <>
        {!item.draft && <button className="lw-primary" onClick={() => send('draft')}>{title}</button>}
        <button onClick={() => send('later')}>Later</button>
        <button onClick={() => send(item.rating ? 'undo' : 'useful')}>{item.rating ? 'Undo useful' : 'Useful'}</button>
        {!item.urgent && <button onClick={() => send('dismiss')}>Not relevant</button>}
        <button onClick={() => send('resolve')}>Resolve</button>
      </> : item.status === 'resolved' ? !item.cleared && <button onClick={() => send('reopen')}>Reopen</button> :
        <button onClick={() => send('undo')}>Undo</button>}
    </div>}
  </article>;
}

function WatchControls({ watch, command, edit, active }: {
  watch: Watch; command: Command; edit: () => void; active: Set<string>;
}) {
  const [confirm, setConfirm] = useState(false);
  const { plan, data, paused, stopped } = watch;
  const manage = (action: string) => command(watch, 'manage', { action });
  const file = data.file;
  const others = data.items.filter(i => !active.has(watch.id + '/' + i.key));
  return <details className="lw-watch">
    <summary>{plan.state} · {labels[plan.topic]}{plan.focus && ' · ' + plan.focus}
      {' · '}{stopped ? 'Ended' : paused ? 'Paused' : (!data.checked_at ? 'Waiting for first check' : 'Active')}
      {others.length > 0 && ' · ' + others.length + ' more'}</summary>
    <p>{plan.goal}</p>
    <small>Daily briefing at {String(plan.hour).padStart(2, '0')}:00 ET
      {plan.until && ' through ' + plan.until}{!paused && !stopped && ' · Next check ' + when(watch.due_at) + ' ET'}</small>
    {watch.sources.length > 0 && !data.checked_at && <p>{watch.sources.join(' · ')} · First check establishes a baseline.</p>}
    {Object.entries(data.coverage).map(([name, status]) =>
      <p key={name}>{name} · {status.status}{status.success && ' · Last evidence ' + when(status.success) + ' ET'}</p>)}
    <div className="lw-row">
      {!paused && !stopped && <button onClick={() => manage('check')}>Queue check</button>}
      {!stopped && <button onClick={() => manage(paused ? 'resume' : 'pause')}>{paused ? 'Resume' : 'Pause'}</button>}
      <button onClick={edit}>Edit schedule</button>
      {confirm ? <><button onClick={() => manage('remove')}>Delete watch and drafts</button>
        <button onClick={() => setConfirm(false)}>Cancel</button></> :
        <button onClick={() => setConfirm(true)}>Remove</button>}
    </div>
    {!paused && !stopped && plan.topic === 'pricing' && <QuoteEditor watch={watch} command={command} />}
    {!paused && !stopped && plan.topic === 'notices' && plan.state === 'NJ' && <div className="lw-editor">
      <label>Check NJ file characters · values-only XLSX or CSV, up to 1.5 MB
        <input type="file" accept=".xlsx,.csv" onChange={event => {
          const upload = event.target.files?.[0];
          event.target.value = '';
          if (!upload) return;
          const form = new FormData();
          form.set('workbook', upload);
          void command(watch, 'file', form);
        }} /></label>
      <small>Upload a replacement with the same layout to recheck. No file is retained or submitted.</small>
      {file && <p>{when(file.as_of)} ET · {file.count} flagged cells. {file.review && 'Layout changed. Review manually.'}
        {' '}This check cannot confirm filing acceptance.</p>}
    </div>}
    {others.filter(i => i.status === 'open').map(i =>
      <Finding key={i.key + i.version} watch={watch} item={i} command={command} />)}
    {others.some(i => i.status !== 'open') && <details>
      <summary>Later, dismissed and resolved</summary>
      {others.filter(i => i.status !== 'open').map(i =>
        <Finding key={i.key + i.version} watch={watch} item={i} command={command} />)}
    </details>}
    <details><summary>Recent activity</summary>
      {data.history.slice(0, 12).map((event, n) => <p key={n}>{when(event.at)} ET · {event.event}</p>)}
    </details>
  </details>;
}


export function WatchDesk({ request, onClear }: {request: {goal: string} | null; onClear: () => void}) {
  const [inbox, setInbox] = useState<Inbox | null>(null);
  const [editor, setEditor] = useState<{plan: Plan; watch?: Watch; id: string} | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const desk = useRef<HTMLElement>(null);
  const sequence = useRef(0);
  const session = useRef(localStorage.getItem('secretary_token'));
  const refresh = useCallback(async () => {
    const current = ++sequence.current;
    const token = localStorage.getItem('secretary_token');
    if (token !== session.current) {
      setInbox(null);
      setEditor(null);
      setNotice('');
      session.current = token;
    }
    try {
      let result = await api.get<Inbox>(base);
      if (current !== sequence.current) return;
      const latest = localStorage.getItem('secretary_token');
      if (token !== latest) {
        setInbox(null);
        setEditor(null);
        setNotice('');
        session.current = latest;
        result = await api.get<Inbox>(base);
        if (current !== sequence.current || latest !== localStorage.getItem('secretary_token')) return;
      }
      if (!Array.isArray(result?.watches) || !Array.isArray(result?.briefing)) throw new Error('Could not verify private briefing.');
      setInbox(result);
      setError('');
    } catch (e) {
      if (current === sequence.current) {
        setInbox(null);
        setEditor(null);
        setError(message(e));
      }
    }
  }, []);
  useEffect(() => {
    void refresh();
    const timer = window.setInterval(() => {
      if (document.visibilityState !== 'hidden') void refresh();
    }, 60000);
    window.addEventListener('focus', refresh);
    window.addEventListener('storage', refresh);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener('focus', refresh);
      window.removeEventListener('storage', refresh);
    };
  }, [refresh]);

  const preview = useCallback(async (goal: string, cancelled: () => boolean = () => false) => {
    setError('');
    setBusy(true);
    setNotice('');
    try {
      const token = session.current;
      const plan = await api.post<Plan>(base + '/preview', { goal });
      if (!cancelled() && token === session.current && token === localStorage.getItem('secretary_token')) {
        setEditor({ id: crypto.randomUUID(), plan });
        desk.current?.scrollIntoView?.({ block: 'nearest' });
      }
    } catch (e) {
      if (!cancelled()) setError(message(e));
    } finally {
      if (!cancelled()) setBusy(false);
    }
  }, []);
  useEffect(() => {
    if (!request) return;
    let cancelled = false;
    void preview(request.goal, () => cancelled);
    return () => { cancelled = true; };
  }, [request, preview]);

  async function perform(work: () => Promise<unknown>, confirmation: string) {
    if (session.current !== localStorage.getItem('secretary_token')) {
      await refresh();
      return false;
    }
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await work();
      await refresh();
      setNotice(confirmation);
      return true;
    } catch (e) {
      await refresh();
      setError(message(e));
      return false;
    } finally {
      setBusy(false);
    }
  }
  const command: Command = (watch, path, payload) => {
    const url = base + '/' + watch.id + '/' + path;
    return perform(() => payload instanceof FormData ?
      api.upload(url + '?revision=' + watch.revision, payload) :
      api.post(url, { ...payload, revision: watch.revision }),
      path === 'manage' && !(payload instanceof FormData) && payload.action === 'check' ?
        'Check queued for the worker. Results refresh here.' : 'Saved privately.');
  };
  const cancel = () => { setEditor(null); onClear(); };
  const savePlan = async (plan: Plan) => {
    if (!editor) return;
    const ok = editor.watch ? await command(editor.watch, 'manage', {action: 'edit', plan}) :
      await perform(() => api.post(base, {plan, request_id: editor.id}),
        'Watch saved. Open its settings below for inputs and check status.');
    if (ok) cancel();
  };
  const active = new Set(inbox?.briefing.map(b => b.watch_id + '/' + b.key));
  const gaps = inbox?.watches.filter(w => !w.paused && !w.stopped && (
    Object.values(w.data.coverage).some(c => /unavailable|stale|incomplete/i.test(c.status)) ||
    Date.parse(w.due_at) < Date.parse(inbox.as_of) - 15 * 60000
  )) ?? [];
  return <section className="lw-desk" aria-label="Lola private briefing" ref={desk}>
    <div className="lw-row lw-line">
      <div><small>ONLY YOU · EASTERN TIME</small><h3>My private briefing</h3></div>
      <div className="lw-row">
        <button disabled={busy} onClick={() => void refresh()}>Refresh</button>
        <button disabled={busy || !!editor} onClick={() => setEditor({ plan: blank, id: crypto.randomUUID() })}>
          + New watch
        </button>
      </div>
    </div>
    {error && <p className="lw-warning" role="alert">{error}</p>}
    <div role="status">{busy ? 'Working…' : notice}</div>
    <fieldset disabled={busy}>
      {editor && <PlanEditor key={editor.id} initial={editor.plan} editing={!!editor.watch}
        preview={preview} submit={savePlan} cancel={cancel} />}
      {gaps.length > 0 && <p className="lw-warning">
        {gaps.length} overdue or incomplete {gaps.length === 1 ? 'check' : 'checks'}. Review the sources below.
      </p>}
      {inbox && <>
        {!inbox.watches.length && !editor && <p>Try asking Lola to “Watch NJ rules for RTDs.” You’ll review the scope before saving.</p>}
        {inbox.briefing.map(({watch_id, key}) => {
          const watch = inbox.watches.find(w => w.id === watch_id);
          const item = watch?.data.items.find(i => i.key === key);
          return watch && item && <Finding key={watch.id + key + item.version} watch={watch} item={item} command={command} />;
        })}
        {inbox.extra > 0 && <p>{inbox.extra} more routine findings in your watches.</p>}
        {inbox.watches.length > 0 && <h4>My watches · {inbox.watches.length}</h4>}
        {inbox.watches.map(w => <WatchControls key={w.id} watch={w} command={command} active={active}
          edit={() => {
            setEditor({id: crypto.randomUUID(), watch: w, plan: w.plan});
            desk.current?.scrollIntoView?.({block: 'start'});
          }} />)}
      </>}
    </fieldset>
  </section>;
}
