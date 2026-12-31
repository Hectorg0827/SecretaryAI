import { useCallback, useEffect, useState, type ReactNode } from 'react';
import toast from 'react-hot-toast';
import { communications, type EmailDraftResult } from '../../lib/communicationsApi';
import { tl } from '../../lib/i18n';
import { meet, type CallReview, type MeetCall, type SuggestedTask } from '../../lib/meetApi';

type RenderDraft = (draft: EmailDraftResult, onDone: () => void) => ReactNode;

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : tl('Something went wrong', 'Algo salió mal');
}

function callTitle(call: MeetCall): string {
  const when = new Date(call.started_at).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' });
  const people = call.people.slice(0, 3).join(', ') + (call.people.length > 3 ? ` +${call.people.length - 3}` : '');
  return people ? `${when} · ${people}` : when;
}

function isGoogleSignIn(raw: string): boolean {
  try {
    const url = new URL(raw);
    return url.protocol === 'https:' && url.host === 'accounts.google.com';
  } catch {
    return false;
  }
}

/** What Lola suggests after one call. Nothing is saved or sent until a person says so. */
function Review({ call, review, onTasksSaved, renderDraft }: {
  call: MeetCall; review: CallReview; onTasksSaved: () => void; renderDraft: RenderDraft;
}) {
  const [tasks, setTasks] = useState(review.tasks.map((task) => ({ ...task, keep: true })));
  const [saved, setSaved] = useState(false);
  const [to, setTo] = useState('');
  const [subject, setSubject] = useState(review.email?.subject ?? '');
  const [body, setBody] = useState(review.email?.body ?? '');
  const [draft, setDraft] = useState<EmailDraftResult | null>(null);
  const [emailDone, setEmailDone] = useState(false);
  const [busy, setBusy] = useState(false);
  const kept = tasks.filter((t) => t.keep && t.title.trim());

  const change = (index: number, update: Partial<SuggestedTask & { keep: boolean }>) =>
    setTasks((all) => all.map((t, i) => (i === index ? { ...t, ...update } : t)));

  async function run(work: () => Promise<void>) {
    setBusy(true);
    try {
      await work();
    } catch (err) {
      toast.error(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  const save = () => run(async () => {
    await meet.saveTasks(callTitle(call).slice(0, 200),
      kept.map(({ title, owner_name, due_date, quote }) => ({ title, owner_name, due_date, quote })));
    setSaved(true);
    toast.success(tl(`Saved ${kept.length} task(s)`, `${kept.length} tarea(s) guardada(s)`));
    onTasksSaved();
  });

  const makeDraft = () => run(async () => {
    setDraft(await communications.draftWritten({ to: to.trim(), subject, body, language: review.language }));
  });

  return (
    <div className="mt-2 space-y-3 rounded border bg-slate-50 p-3 text-sm" data-testid="call-review">
      <p className="text-xs text-slate-600">
        {tl("Lola's suggestions. Check them: speech recognition can get names and numbers wrong.",
          'Sugerencias de Lola. Revíselas: la transcripción puede equivocarse en nombres y números.')}
      </p>
      {!review.complete && (
        <p role="alert" className="text-xs text-amber-700">
          {tl('This call was very long, so Lola read only the first part.',
            'La llamada fue muy larga; Lola leyó solo la primera parte.')}
        </p>
      )}
      <div>
        <p className="font-medium">{tl('Summary', 'Resumen')}</p>
        <ul className="list-disc pl-5">{review.summary.map((line, i) => <li key={`${i}-${line}`}>{line}</li>)}</ul>
      </div>
      <div>
        <p className="font-medium">{tl('Tasks', 'Tareas')}</p>
        {tasks.length === 0 && <p className="text-slate-500">{tl('No tasks found.', 'No se encontraron tareas.')}</p>}
        {!saved && tasks.map((task, i) => (
          <div key={`${i}-${task.quote}`} className="mt-2 flex gap-2" data-testid="suggested-task">
            <input type="checkbox" aria-label={tl(`Keep task ${i + 1}`, `Conservar tarea ${i + 1}`)} checked={task.keep}
              onChange={(e) => change(i, { keep: e.target.checked })} />
            <div className="min-w-0 flex-1 space-y-1">
              <input aria-label={tl(`Task ${i + 1}`, `Tarea ${i + 1}`)} className="w-full rounded border px-2 py-1"
                maxLength={500} value={task.title} onChange={(e) => change(i, { title: e.target.value })} />
              <div className="flex flex-wrap gap-2">
                <input aria-label={tl(`Owner of task ${i + 1}`, `Responsable de la tarea ${i + 1}`)}
                  className="rounded border px-2 py-1" maxLength={120} placeholder={tl('Owner', 'Responsable')}
                  value={task.owner_name ?? ''} onChange={(e) => change(i, { owner_name: e.target.value || null })} />
                <input type="date" aria-label={tl(`Due date of task ${i + 1}`, `Fecha de la tarea ${i + 1}`)}
                  className="rounded border px-2 py-1" value={task.due_date ?? ''}
                  onChange={(e) => change(i, { due_date: e.target.value || null })} />
              </div>
              <p className="text-xs text-slate-500">“{task.quote}”</p>
            </div>
          </div>
        ))}
        {saved && <p className="text-emerald-700">{tl('Saved to your follow-ups below.', 'Guardadas en sus seguimientos, abajo.')}</p>}
        {!saved && tasks.length > 0 && (
          <button disabled={busy || kept.length === 0} onClick={save}
            className="mt-2 rounded bg-blue-600 px-3 py-1 text-white disabled:opacity-50">
            {tl('Save checked tasks', 'Guardar las tareas marcadas')}
          </button>
        )}
      </div>
      {review.email && !emailDone && (
        <div className="space-y-2">
          <p className="font-medium">{tl('Thank-you email', 'Correo de agradecimiento')}</p>
          {draft ? renderDraft(draft, () => { setDraft(null); setEmailDone(true); }) : (
            <>
              <input aria-label={tl('Send to', 'Enviar a')} type="email" className="w-full rounded border px-2 py-1"
                placeholder={tl('Their email address', 'Correo electrónico del destinatario')} value={to}
                onChange={(e) => setTo(e.target.value)} />
              <input aria-label={tl('Email subject', 'Asunto del correo')} className="w-full rounded border px-2 py-1"
                value={subject} onChange={(e) => setSubject(e.target.value)} />
              <textarea aria-label={tl('Email message', 'Mensaje del correo')} className="h-40 w-full rounded border px-2 py-1"
                value={body} onChange={(e) => setBody(e.target.value)} />
              <button disabled={busy || !to.trim() || !body.trim()} onClick={makeDraft}
                className="rounded border px-3 py-1 disabled:opacity-50">
                {tl('Prepare for approval (does not send)', 'Preparar para aprobación (no se envía)')}
              </button>
            </>
          )}
        </div>
      )}
    </div>
  );
}

export function MeetCalls({ onTasksSaved, renderDraft }: { onTasksSaved: () => void; renderDraft: RenderDraft }) {
  const [state, setState] = useState<'loading' | 'hidden' | 'off' | 'on'>('loading');
  const [calls, setCalls] = useState<MeetCall[] | null>(null);
  const [open, setOpen] = useState<{ call: MeetCall; review: CallReview } | null>(null);
  const [reading, setReading] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    try {
      const status = await meet.status();
      setState(!status.available ? 'hidden' : status.connected ? 'on' : 'off');
    } catch {
      setState('hidden');   // pasted notes still work
    }
  }, []);

  useEffect(() => {
    const url = new URL(window.location.href);
    const result = url.searchParams.get('meet');
    if (result) {
      if (result === 'connected') toast.success(tl('Google Meet connected', 'Google Meet conectado'));
      else toast.error(tl('Google Meet was not connected.', 'Google Meet no se conectó.'));
      url.searchParams.delete('meet');
      window.history.replaceState({}, '', url.toString());
    }
    void refresh();
  }, [refresh]);

  async function run(work: () => Promise<void>) {
    setBusy(true);
    try {
      await work();
    } catch (err) {
      toast.error(errorText(err));
      await refresh();   // the connection may have ended
    } finally {
      setBusy(false);
      setReading(null);
    }
  }

  const connect = () => run(async () => {
    const { url } = await meet.connectUrl();
    if (!isGoogleSignIn(url)) throw new Error(tl('Could not start Google sign-in', 'No se pudo iniciar Google'));
    window.location.href = url;
  });
  const disconnect = () => run(async () => {
    await meet.disconnect();
    setCalls(null);
    setOpen(null);
    setState('off');
  });
  const load = () => run(async () => { setCalls((await meet.calls()).items); });
  const read = (call: MeetCall) => {
    setReading(call.id);
    void run(async () => { setOpen({ call, review: await meet.review(call.id) }); });
  };

  if (state === 'loading' || state === 'hidden') return null;

  return (
    <section className="space-y-2 rounded border p-3 text-sm" data-testid="meet-calls">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="font-medium">Google Meet</p>
        {state === 'off' ? (
          <button disabled={busy} onClick={connect} className="rounded bg-blue-600 px-3 py-1 text-white disabled:opacity-50">
            {tl('Connect Google Meet', 'Conectar Google Meet')}
          </button>
        ) : (
          <div className="flex gap-2">
            <button disabled={busy} onClick={load} className="rounded bg-blue-600 px-3 py-1 text-white disabled:opacity-50">
              {tl('Show my recent calls', 'Ver mis llamadas recientes')}
            </button>
            <button disabled={busy} onClick={disconnect} className="rounded border px-3 py-1 disabled:opacity-50">
              {tl('Disconnect', 'Desconectar')}
            </button>
          </div>
        )}
      </div>
      <p className="text-xs text-slate-500">
        {tl('Shows calls you organized in the last 30 days. Turn on transcripts during the call, and make sure everyone agrees to it. When you ask for a review, the transcript goes to our AI provider; Lion BI does not keep it.',
          'Muestra las llamadas que usted organizó en los últimos 30 días. Active la transcripción durante la llamada y asegúrese de que todos estén de acuerdo. Al pedir una revisión, la transcripción va a nuestro proveedor de IA; Lion BI no la guarda.')}
      </p>
      {state === 'on' && calls && (
        <ul className="divide-y rounded border">
          {calls.length === 0 && <li className="p-3 text-slate-500">{tl('No finished calls found.', 'No se encontraron llamadas terminadas.')}</li>}
          {calls.map((call) => (
            <li key={call.id} className="p-3" data-testid="meet-call">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span>{callTitle(call)}</span>
                {call.has_transcript ? (
                  <button disabled={busy} onClick={() => read(call)} className="rounded border px-2 py-0.5 text-xs disabled:opacity-50">
                    {reading === call.id ? tl('Reading…', 'Leyendo…') : tl('Review with Lola', 'Revisar con Lola')}
                  </button>
                ) : <span className="text-xs text-slate-500">{tl('No transcript', 'Sin transcripción')}</span>}
              </div>
              {open?.call.id === call.id && (
                <Review key={call.id} call={call} review={open.review} onTasksSaved={onTasksSaved} renderDraft={renderDraft} />
              )}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
