import { useCallback, useEffect, useRef, useState } from 'react';
import { FileSpreadsheet, FileText, X } from 'lucide-react';
import { tl, useT, type Lang } from '../lib/i18n';
import { columnsFor, firstDraft, studio, type Catalog, type Definition, type FileKind, type Offer, type ReportResult, type Saved } from '../lib/reportStudio';
import { presetRange } from './insights/salesReport';
import { ReportView } from './reportstudio/ReportView';
import { WhoSeesWhat } from './reportstudio/WhoSeesWhat';
import './reportstudio/report-studio.css';

type Quick = 'mtd' | 'last_month' | 'qtd' | 'ytd';
const QUICK: Quick[] = ['mtd', 'last_month', 'qtd', 'ytd'];
const quickName = (q: Quick) => ({ mtd: tl('This month', 'Este mes'), last_month: tl('Last month', 'Mes pasado'),
  qtd: tl('This quarter', 'Este trimestre'), ytd: tl('This year', 'Este año') })[q];
const reason = (e: unknown, other: string) => e instanceof Error && e.message ? e.message : other;

function download(file: { filename: string; mime: string; content_base64: string }) {
  const bytes = Uint8Array.from(atob(file.content_base64), (c) => c.charCodeAt(0));
  const url = URL.createObjectURL(new Blob([bytes], { type: file.mime }));
  const link = document.createElement('a');
  link.href = url; link.download = file.filename; link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function Builder({ catalog, lang }: { catalog: Catalog; lang: Lang }) {
  const words = catalog.labels[lang];
  const [draft, setDraft] = useState<Definition>(() => firstDraft(catalog.reports[0], presetRange('mtd')));
  const [saved, setSaved] = useState<Saved[]>([]);
  const [open, setOpen] = useState<Saved | null>(null);
  const [name, setName] = useState('');
  const [result, setResult] = useState<ReportResult | null>(null);
  const [busy, setBusy] = useState<'run' | 'save' | FileKind | null>(null);
  const [message, setMessage] = useState<{ text: string; bad?: boolean } | null>(null);
  const [custom, setCustom] = useState(false);
  const asked = useRef(0);
  const offer = catalog.reports.find((r) => r.report === draft.report) as Offer;
  const columns = columnsFor(offer, draft.group_by);

  const loadSaved = useCallback(async () => {
    try { setSaved((await studio.saved()).reports); }
    catch { setMessage({ bad: true, text: tl('Your saved reports could not be read.', 'No se pudieron leer sus informes guardados.') }); }
  }, []);
  useEffect(() => { void loadSaved(); }, [loadSaved]);

  // Old figures never stay on screen beside new choices.
  const change = (next: Definition) => { asked.current += 1; setDraft(next); setResult(null); setMessage(null); setBusy(null); };
  const pick = (o: Offer) => { setOpen(null); setName(''); setCustom(false); change(firstDraft(o, presetRange('mtd'))); };
  const group = (g: string) => {
    const kept = draft.columns.filter((c) => columnsFor(offer, g).includes(c));
    change({ ...draft, group_by: g, columns: kept.length ? kept : columnsFor(offer, g).slice(0, 2) });
  };
  const toggle = (c: string) => change({ ...draft, columns: draft.columns.includes(c) ? draft.columns.filter((x) => x !== c)
    : columns.filter((x) => x === c || draft.columns.includes(x)) });

  const run = async (definition = draft) => {
    const mine = ++asked.current;
    setBusy('run'); setMessage(null); setResult(null);
    try { const r = await studio.run(definition); if (mine === asked.current) setResult(r); }
    catch (e) { if (mine === asked.current) setMessage({ bad: true, text: reason(e, tl('The report could not be made. Try again.', 'No se pudo hacer el informe. Intente de nuevo.')) }); }
    finally { if (mine === asked.current) setBusy(null); }
  };
  const openSaved = (s: Saved) => { setOpen(s); setName(s.name); setCustom(true); change(s.definition); void run(s.definition); };
  const file = async (kind: FileKind) => {
    const mine = asked.current;
    setBusy(kind); setMessage(null);
    try { const f = await studio.file(draft, kind, lang, name); if (mine === asked.current) download(f); }
    catch (e) { if (mine === asked.current) setMessage({ bad: true, text: reason(e, tl('The file could not be made.', 'No se pudo crear el archivo.')) }); }
    finally { if (mine === asked.current) setBusy(null); }
  };
  const save = async (asNew: boolean) => {
    setBusy('save'); setMessage(null);
    try {
      const { id } = open && !asNew ? await studio.update(open.id, name.trim(), draft) : await studio.save(name.trim(), draft);
      setOpen({ id, name: name.trim(), definition: draft });
      await loadSaved();
      setMessage({ text: tl('Saved. Open it any time from “My reports”; it always shows fresh figures.', 'Guardado. Ábralo cuando quiera desde «Mis informes»; siempre muestra cifras actuales.') });
    } catch (e) { setMessage({ bad: true, text: reason(e, tl('The report was not saved.', 'El informe no se guardó.')) }); }
    finally { setBusy(null); }
  };
  const remove = async (s: Saved) => {
    if (!window.confirm(tl(`Delete “${s.name}”?`, `¿Eliminar «${s.name}»?`))) return;
    try { await studio.remove(s.id); if (open?.id === s.id) { setOpen(null); setName(''); } await loadSaved(); }
    catch (e) { setMessage({ bad: true, text: reason(e, tl('The report was not deleted.', 'El informe no se eliminó.')) }); }
  };

  const quick = custom ? null : QUICK.find((q) => { const [a, b] = presetRange(q); return a === draft.start && b === draft.end; });
  const ready = draft.columns.length > 0 && (!offer.dated || Boolean(draft.start && draft.end));
  const title = open?.name ?? `${words[`report.${draft.report}`]}${offer.groups.length > 1 ? ` ${tl('by', 'por')} ${words[draft.group_by].toLowerCase()}` : ''}`;
  return <div className="studio__stack">
    {saved.length > 0 && <section aria-label={tl('My reports', 'Mis informes')}>
      <h3>{tl('My reports', 'Mis informes')}</h3>
      <ul className="studio__saved">{saved.map((s) => <li key={s.id}>
        <button type="button" onClick={() => openSaved(s)}>{s.name}</button>
        <button type="button" aria-label={`${tl('Delete', 'Eliminar')} ${s.name}`} onClick={() => void remove(s)}><X size={16} aria-hidden="true" /></button>
      </li>)}</ul>
    </section>}
    <section>
      <h3>{tl('1. Pick a report', '1. Elija un informe')}</h3>
      <div className="studio__kinds">{catalog.reports.map((r) => <button key={r.report} type="button" aria-pressed={r.report === draft.report} onClick={() => pick(r)}>
        <strong>{words[`report.${r.report}`]}</strong><span>{words[`about.${r.report}`]}</span></button>)}</div>
    </section>
    <section>
      <h3>{tl('2. Choose what it shows', '2. Elija qué muestra')}</h3>
      <div className="studio__panel">
        {offer.own_customers === 0 && <p className="studio__message">{tl('No customers are assigned to you yet, so this report will be empty. Ask the owner to assign them.',
          'Aún no tiene clientes asignados, así que este informe saldrá vacío. Pida al dueño que se los asigne.')}</p>}
        {offer.dated && <div><h3>{tl('Dates', 'Fechas')}</h3>
          <div className="studio__chips">
            {QUICK.map((q) => <button key={q} type="button" className="studio__chip" aria-pressed={q === quick}
              onClick={() => { const [start, end] = presetRange(q); setCustom(false); change({ ...draft, start, end }); }}>{quickName(q)}</button>)}
            <button type="button" className="studio__chip" aria-pressed={!quick} onClick={() => setCustom(true)}>{tl('Other dates', 'Otras fechas')}</button>
          </div>
          {!quick && <div className="studio__dates">
            <label className="studio__field">{tl('From', 'Desde')}<input type="date" value={draft.start ?? ''} max={draft.end ?? undefined} onChange={(e) => change({ ...draft, start: e.target.value })} /></label>
            <label className="studio__field">{tl('To', 'Hasta')}<input type="date" value={draft.end ?? ''} min={draft.start ?? undefined} max={presetRange('mtd')[1]} onChange={(e) => change({ ...draft, end: e.target.value })} /></label>
          </div>}
        </div>}
        {offer.groups.length > 1 && <div><h3>{tl('One row for each', 'Una fila por cada')}</h3>
          <div className="studio__chips">{offer.groups.map((g) => <button key={g} type="button" className="studio__chip" aria-pressed={g === draft.group_by} onClick={() => group(g)}>{words[g]}</button>)}</div></div>}
        <div><h3>{tl('Columns', 'Columnas')}</h3>
          <div className="studio__chips">{columns.map((c) => <button key={c} type="button" className="studio__chip" aria-pressed={draft.columns.includes(c)} onClick={() => toggle(c)}>{words[c]}</button>)}</div></div>
        <div className="studio__actions">
          <button type="button" className="studio__button studio__button--main" disabled={!ready || busy !== null} onClick={() => void run()}>
            {busy === 'run' ? tl('Reading QuickBooks…', 'Leyendo QuickBooks…') : tl('Make report', 'Hacer informe')}</button>
          {!draft.columns.length && <span className="studio__hint" style={{ margin: 0 }}>{tl('Choose at least one column.', 'Elija al menos una columna.')}</span>}
        </div>
      </div>
    </section>
    {message && <p role={message.bad ? 'alert' : 'status'} className={`studio__message ${message.bad ? 'studio__message--bad' : ''}`}>{message.text}</p>}
    {result && <ReportView key={result.read_at} result={result} words={words} lang={lang} title={title}
      actions={<div className="studio__actions">
        <button type="button" className="studio__button" disabled={busy !== null} onClick={() => void file('xlsx')}><FileSpreadsheet size={16} aria-hidden="true" />{busy === 'xlsx' ? '…' : 'Excel'}</button>
        <button type="button" className="studio__button" disabled={busy !== null} onClick={() => void file('pdf')}><FileText size={16} aria-hidden="true" />{busy === 'pdf' ? '…' : 'PDF'}</button>
        <button type="button" className="studio__button" disabled={busy !== null} onClick={() => void file('csv')}>{busy === 'csv' ? '…' : 'CSV'}</button>
      </div>} />}
    {result && <form className="studio__panel" onSubmit={(e) => { e.preventDefault(); if (name.trim() && !busy) void save(false); }}>
      <h2>{tl('Keep this report', 'Guardar este informe')}</h2>
      <div className="studio__actions">
        <input type="text" value={name} maxLength={100} onChange={(e) => setName(e.target.value)} aria-label={tl('Report name', 'Nombre del informe')}
          placeholder={tl('Give it a name', 'Póngale un nombre')} style={{ flex: '1 1 240px' }} />
        <button type="submit" className="studio__button studio__button--main" disabled={!name.trim() || busy !== null}>{open ? tl('Save changes', 'Guardar cambios') : tl('Save', 'Guardar')}</button>
        {open && <button type="button" className="studio__button" disabled={!name.trim() || busy !== null} onClick={() => void save(true)}>{tl('Save as new', 'Guardar como nuevo')}</button>}
      </div>
    </form>}
  </div>;
}

export function ReportStudio() {
  const { lang } = useT();
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [failed, setFailed] = useState(false);
  const [tab, setTab] = useState<'build' | 'access'>('build');
  const load = useCallback(async () => {
    setFailed(false);
    try { setCatalog(await studio.catalog()); } catch { setFailed(true); }
  }, []);
  useEffect(() => { void load(); }, [load]);

  return <div className="h-full overflow-y-auto"><div className="studio">
    <h1>{tl('Report Studio', 'Estudio de informes')}</h1>
    <p className="studio__lead">{tl('Build your own report from QuickBooks, then save it or download it.', 'Cree su propio informe con QuickBooks y luego guárdelo o descárguelo.')}</p>
    {catalog?.can_manage ? <div className="studio__tabs" role="tablist">
      <button type="button" role="tab" aria-selected={tab === 'build'} onClick={() => setTab('build')}>{tl('Build a report', 'Crear un informe')}</button>
      <button type="button" role="tab" aria-selected={tab === 'access'} onClick={() => setTab('access')}>{tl('Who sees what', 'Quién ve qué')}</button>
    </div> : <div style={{ height: 24 }} />}
    {failed ? <p className="studio__message studio__message--bad" role="alert">{tl('Report Studio could not be opened.', 'No se pudo abrir el Estudio de informes.')}{' '}
      <button type="button" className="studio__quiet" onClick={() => void load()}>{tl('Try again', 'Intentar de nuevo')}</button></p>
      : !catalog ? <p role="status" className="studio__lead">{tl('Loading…', 'Cargando…')}</p>
      : tab === 'access' && catalog.can_manage ? <WhoSeesWhat words={catalog.labels[lang]} />
      : catalog.reports.length ? <Builder catalog={catalog} lang={lang} />
      : <p className="studio__empty"><strong>{tl('No reports for you yet', 'Aún no hay informes para usted')}</strong>
        {tl('The owner chooses who can open each report. Ask them to add you under Report Studio → Who sees what.', 'El dueño elige quién puede abrir cada informe. Pídale que le agregue en Estudio de informes → Quién ve qué.')}</p>}
  </div></div>;
}
