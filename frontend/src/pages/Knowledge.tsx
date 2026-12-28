import { useEffect, useState } from 'react';
import {
  workspace, type KnowledgeAnswer, type KnowledgeDoc, type OfficeTemplate,
} from '../lib/workspace';

const CATEGORIES = [
  ['process', 'Process / how we do it'], ['how_to', 'How-to'],
  ['company_rule', 'Company rule'], ['policy', 'Policy'],
] as const;
const STAFF_ROLES = ['sales_rep', 'back_office', 'warehouse', 'compliance', 'accounting'] as const;

/** Company knowledge base, "Ask Lola" with citations, and office templates. */
export function Knowledge() {
  const [docs, setDocs] = useState<KnowledgeDoc[]>([]);
  const [canEdit, setCanEdit] = useState(false);
  const [question, setQuestion] = useState('');
  const [answer, setAnswer] = useState<KnowledgeAnswer | null>(null);
  const [error, setError] = useState('');
  const [open, setOpen] = useState<string | null>(null);
  const [draft, setDraft] = useState({ title: '', body: '', category: 'process', visible_roles: [] as string[] });
  const [editing, setEditing] = useState<string | null>(null);
  const [templates, setTemplates] = useState<OfficeTemplate[]>([]);
  const [chosen, setChosen] = useState<OfficeTemplate | null>(null);
  const [values, setValues] = useState<Record<string, string>>({});
  const [filled, setFilled] = useState<{ text: string; missing: string[] } | null>(null);

  const load = async () => {
    try {
      const result = await workspace.knowledge();
      setDocs(result.documents);
      setCanEdit(result.can_edit);
    } catch {
      setError('Could not load company documents.');
    }
    workspace.officeTemplates().then((r) => setTemplates(r.templates)).catch(() => setTemplates([]));
  };
  useEffect(() => { void load(); }, []);

  const ask = async (event: React.FormEvent) => {
    event.preventDefault();
    if (question.trim().length < 2) return;
    setError('');
    try {
      setAnswer(await workspace.ask(question.trim()));
    } catch {
      setError('Lola could not answer right now.');
    }
  };

  const save = async (event: React.FormEvent) => {
    event.preventDefault();
    setError('');
    try {
      if (editing) await workspace.updateDoc(editing, draft); else await workspace.addDoc(draft);
      startOver();
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save the document.');
    }
  };

  const startOver = () => { setEditing(null); setDraft({ title: '', body: '', category: 'process', visible_roles: [] }); };
  const change = (doc: KnowledgeDoc) => {
    setEditing(doc.id);
    setDraft({ title: doc.title, body: doc.body, category: doc.category, visible_roles: doc.visible_roles ?? [] });
    document.getElementById('kb-form')?.scrollIntoView?.({ block: 'start' });
  };
  const hide = async (doc: KnowledgeDoc) => {
    try {
      await workspace.updateDoc(doc.id, { archived: true });
      if (editing === doc.id) startOver();
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not remove the document.');
    }
  };

  const fill = async () => {
    if (!chosen) return;
    try {
      setFilled(await workspace.renderTemplate(chosen.id, values));
    } catch {
      setError('Could not fill the template.');
    }
  };

  return (
    <div className="h-full overflow-y-auto p-6 space-y-6 text-ink">
      <h1 className="text-xl font-semibold">Company knowledge</h1>
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}

      <form onSubmit={ask} className="flex gap-2" aria-label="Ask Lola">
        <label className="sr-only" htmlFor="kb-question">Ask Lola about how we do things</label>
        <input id="kb-question" value={question} onChange={(e) => setQuestion(e.target.value)} maxLength={500}
          placeholder='e.g. "How do we do a state registration?"'
          className="flex-1 rounded-lg border px-3 py-2 text-slate-900" />
        <button type="submit" className="rounded-lg bg-accent px-4 text-sm font-medium text-white hover:bg-accent-strong">Ask Lola</button>
      </form>
      {answer && (
        <section aria-label="Lola's answer" className="rounded-xl border border-line bg-white p-4 text-sm">
          <p className="whitespace-pre-line">{answer.answer}</p>
          {answer.citations.length > 0 && (
            <p className="mt-2 text-xs text-muted">
              Sources: {answer.citations.map((c) => `[${c.ref}] ${c.title}`).join(' · ')}
            </p>
          )}
        </section>
      )}

      <section aria-label="Documents">
        <h2 className="font-medium">Documents you can see</h2>
        <ul className="mt-2 space-y-2">
          {docs.length === 0 && <li className="text-sm text-muted">No documents yet.</li>}
          {docs.map((doc) => (
            <li key={doc.id} className="rounded-xl border border-line bg-white p-3">
              <button type="button" className="text-left font-medium" aria-expanded={open === doc.id}
                onClick={() => setOpen(open === doc.id ? null : doc.id)}>
                {doc.title} <span className="text-xs text-muted">({doc.category.replace('_', ' ')})</span>
              </button>
              {open === doc.id && <p className="mt-2 whitespace-pre-line text-sm">{doc.body}</p>}
              {open === doc.id && canEdit && (
                <div className="mt-2 flex gap-3 text-xs">
                  <button type="button" className="underline" onClick={() => change(doc)}>Change</button>
                  <button type="button" className="underline" onClick={() => void hide(doc)}>Remove from the list</button>
                </div>
              )}
            </li>
          ))}
        </ul>
      </section>

      {canEdit && (
        <form id="kb-form" onSubmit={save} aria-label={editing ? 'Change a document' : 'Add a document'} className="space-y-2 rounded-xl border border-line bg-white p-4">
          <h2 className="font-medium">{editing ? 'Change this document' : 'Add a process document or rule'}</h2>
          <label className="block text-sm">Title
            <input value={draft.title} maxLength={200} onChange={(e) => setDraft({ ...draft, title: e.target.value })}
              className="w-full rounded-lg border px-3 py-1.5 text-slate-900" />
          </label>
          <label className="block text-sm">Type
            <select value={draft.category} onChange={(e) => setDraft({ ...draft, category: e.target.value })}
              className="w-full rounded-lg border px-3 py-1.5 text-slate-900">
              {CATEGORIES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </label>
          <label className="block text-sm">Steps / text
            <textarea value={draft.body} rows={6} onChange={(e) => setDraft({ ...draft, body: e.target.value })}
              className="w-full rounded-lg border px-3 py-1.5 text-slate-900" />
          </label>
          <fieldset className="text-sm">
            <legend>Who can see it (none ticked = everyone)</legend>
            {STAFF_ROLES.map((r) => (
              <label key={r} className="mr-3">
                <input type="checkbox" checked={draft.visible_roles.includes(r)}
                  onChange={(e) => setDraft({ ...draft, visible_roles: e.target.checked
                    ? [...draft.visible_roles, r] : draft.visible_roles.filter((x) => x !== r) })} /> {r.replace('_', ' ')}
              </label>
            ))}
          </fieldset>
          <button type="submit" disabled={!draft.title.trim() || !draft.body.trim()}
            className="rounded-lg bg-accent px-4 py-1.5 text-sm font-medium text-white hover:bg-accent-strong disabled:opacity-50">
            {editing ? 'Save changes' : 'Save document'}
          </button>
          {editing && <button type="button" className="ml-3 text-sm underline" onClick={startOver}>Cancel</button>}
        </form>
      )}

      <section aria-label="Office templates">
        <h2 className="font-medium">Office templates and forms</h2>
        {templates.length === 0 && <p className="text-sm text-muted">No templates yet.</p>}
        <div className="flex flex-wrap gap-2 mt-2">
          {templates.map((t) => (
            <button key={t.id} type="button" className="rounded-lg border px-3 py-1 text-sm"
              onClick={() => { setChosen(t); setValues({}); setFilled(null); }}>{t.name}</button>
          ))}
        </div>
        {chosen && (
          <div className="mt-3 space-y-2">
            {chosen.placeholders.map((p) => (
              <label key={p} className="block text-sm">{p.replace(/_/g, ' ')}
                <input value={values[p] ?? ''} maxLength={500}
                  onChange={(e) => setValues({ ...values, [p]: e.target.value })}
                  className="w-full rounded-lg border px-3 py-1.5 text-slate-900" />
              </label>
            ))}
            <button type="button" onClick={fill} className="rounded-lg border px-3 py-1 text-sm">Fill in</button>
            {filled && (
              <div aria-label="Filled template" className="rounded-xl border border-line bg-white p-3 text-sm">
                <p className="whitespace-pre-line">{filled.text}</p>
                {filled.missing.length > 0 && (
                  <p className="mt-1 text-xs text-amber-800">Still missing: {filled.missing.join(', ')}</p>
                )}
              </div>
            )}
          </div>
        )}
      </section>
    </div>
  );
}

export default Knowledge;
