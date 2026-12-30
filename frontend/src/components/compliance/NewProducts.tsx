import { useCallback, useEffect, useState } from 'react';
import {
  complianceDepartmentApi as dept, type NewBrandResult, type TaxClass, type TaxState, type UnfiledBrand,
} from '../../lib/complianceDepartmentApi';
import { currentLang, tl } from '../../lib/i18n';
import { classLabels, errorText, INPUT, PLACES, PRIMARY, SECONDARY } from './shared';

const STATES: TaxState[] = ['NY', 'NJ', 'FL'];

function StartFile({ brand, onDone, onCancel }: { brand: UnfiledBrand | null; onDone: (r: NewBrandResult) => void; onCancel: () => void }) {
  const [form, setForm] = useState({
    brand: brand?.brand ?? '', tax_class: (brand?.guess.tax_class ?? '') as TaxClass | '', abv_pct: brand?.guess.abv_pct ?? '',
    imported: true, organic: false, hemp: false, flavored: false, supplier_email: '', language: currentLang() as 'en' | 'es',
  });
  const [states, setStates] = useState<TaxState[]>(['NY', 'NJ']);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!form.tax_class) return;
    setBusy(true);
    setError('');
    try {
      onDone(await dept.startBrand({
        brand: form.brand.trim(), tax_class: form.tax_class, imported: form.imported, organic: form.organic, hemp: form.hemp, flavored: form.flavored,
        states: form.tax_class === 'non_alcoholic' ? [] : states, language: form.language, qb_item_ids: brand?.products.map((p) => p.item_id) ?? [],
        ...(form.abv_pct.trim() && form.tax_class !== 'non_alcoholic' ? { abv_pct: form.abv_pct.trim() } : {}),
        ...(form.supplier_email.trim() ? { supplier_email: form.supplier_email.trim() } : {}),
      }));
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };
  const tick = (key: 'imported' | 'organic' | 'hemp' | 'flavored', label: string) => (
    <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={form[key]} onChange={(e) => setForm({ ...form, [key]: e.target.checked })} />{label}</label>
  );
  return (
    <form onSubmit={(e) => void submit(e)} className="space-y-3 rounded-xl border border-slate-200 bg-white p-4">
      <h4 className="font-semibold text-slate-900">{tl('Start a compliance file', 'Abrir un expediente')}</h4>
      <div className="grid gap-3 sm:grid-cols-3">
        <label className="text-xs font-medium text-slate-700">{tl('Brand or product', 'Marca o producto')}
          <input required minLength={2} maxLength={120} className={INPUT} value={form.brand} onChange={(e) => setForm({ ...form, brand: e.target.value })} /></label>
        <label className="text-xs font-medium text-slate-700">{tl('Type', 'Tipo')}
          <select required className={INPUT} value={form.tax_class} onChange={(e) => setForm({ ...form, tax_class: e.target.value as TaxClass })}>
            <option value="">{tl('Choose', 'Elija')}</option>
            {Object.entries(classLabels()).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select></label>
        {form.tax_class !== 'non_alcoholic' && (
          <label className="text-xs font-medium text-slate-700">{tl('Alcohol %', 'Alcohol %')}
            <input inputMode="decimal" pattern="\d{1,2}(\.\d{1,3})?|100" className={INPUT} value={form.abv_pct} onChange={(e) => setForm({ ...form, abv_pct: e.target.value })} /></label>
        )}
      </div>
      {form.tax_class !== 'non_alcoholic' && (
        <fieldset className="flex flex-wrap gap-4 text-sm"><legend className="mb-1 text-xs font-medium text-slate-700">{tl('Where will you sell it?', '¿Dónde lo venderá?')}</legend>
          {STATES.map((s) => (
            <label key={s} className="flex items-center gap-2"><input type="checkbox" checked={states.includes(s)}
              onChange={(e) => setStates(e.target.checked ? [...states, s] : states.filter((x) => x !== s))} />{PLACES[`US-${s}`]}</label>
          ))}
        </fieldset>
      )}
      <div className="flex flex-wrap gap-4">
        {tick('imported', tl('Imported', 'Importado'))}
        {tick('organic', tl('Organic', 'Orgánico'))}
        {tick('flavored', tl('Flavored or with added ingredients', 'Con sabor o ingredientes añadidos'))}
        {tick('hemp', tl('Contains hemp THC', 'Contiene THC de cáñamo'))}
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="text-xs font-medium text-slate-700">{tl("Supplier's email (optional)", 'Correo del suplidor (opcional)')}
          <input type="email" maxLength={320} className={INPUT} value={form.supplier_email} onChange={(e) => setForm({ ...form, supplier_email: e.target.value })} /></label>
        <label className="text-xs font-medium text-slate-700">{tl('Write to them in', 'Escribirle en')}
          <select className={INPUT} value={form.language} onChange={(e) => setForm({ ...form, language: e.target.value as 'en' | 'es' })}>
            <option value="en">English</option><option value="es">Español</option>
          </select></label>
      </div>
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
      <div className="flex gap-2">
        <button type="submit" className={PRIMARY} disabled={busy || !form.tax_class}>{busy ? tl('Opening…', 'Abriendo…') : tl('Open the file', 'Abrir expediente')}</button>
        <button type="button" className={SECONDARY} onClick={onCancel}>{tl('Cancel', 'Cancelar')}</button>
      </div>
    </form>
  );
}

function Result({ result, onClose }: { result: NewBrandResult; onClose: () => void }) {
  const [copied, setCopied] = useState(false);
  return (
    <section className="space-y-3 rounded-xl border border-green-200 bg-green-50 p-4 text-sm">
      <p className="font-medium text-green-900">{tl('File opened with these steps, in order:', 'Expediente abierto con estos pasos, en orden:')}</p>
      <ol className="list-decimal space-y-0.5 pl-5">{result.items.map((i) => <li key={i.id}>{i.title}</li>)}</ol>
      {result.warnings.map((w) => <p key={w} role="alert" className="rounded-lg bg-amber-100 p-2 text-amber-900">{w}</p>)}
      {result.missing.length > 0 && (
        <div>
          <p className="font-medium">{result.email_waiting_for_approval
            ? tl('This email to the supplier is waiting for your approval in Inbox:', 'Este correo al suplidor espera su aprobación en la Bandeja:')
            : tl('Email to send to the supplier:', 'Correo para enviar al suplidor:')}</p>
          <pre className="mt-1 whitespace-pre-wrap rounded-lg bg-white p-3 font-sans">{`${result.email.subject}\n\n${result.email.body}`}</pre>
          {!result.email_waiting_for_approval && (
            <button type="button" className={`${SECONDARY} mt-2`}
              onClick={() => { navigator.clipboard.writeText(`${result.email.subject}\n\n${result.email.body}`).then(() => setCopied(true)).catch(() => setCopied(false)); }}>
              {copied ? tl('Copied', 'Copiado') : tl('Copy email', 'Copiar correo')}
            </button>
          )}
        </div>
      )}
      <button type="button" className={SECONDARY} onClick={onClose}>{tl('Done', 'Listo')}</button>
    </section>
  );
}

export function NewProducts({ canEdit }: { canEdit: boolean }) {
  const [brands, setBrands] = useState<UnfiledBrand[] | null>(null);
  const [open, setOpen] = useState<UnfiledBrand | 'blank' | null>(null);
  const [result, setResult] = useState<NewBrandResult | null>(null);
  const [error, setError] = useState('');
  const load = useCallback(() => {
    dept.unfiledBrands().then((r) => { setBrands(r.brands); setError(''); }).catch((e) => { setBrands([]); setError(errorText(e)); });
  }, []);
  useEffect(load, [load]);
  const skip = async (b: UnfiledBrand) => {
    try { await dept.noFileNeeded(b.brand, b.products.map((p) => p.item_id)); load(); } catch (e) { setError(errorText(e)); }
  };
  if (result) return <Result result={result} onClose={() => { setResult(null); load(); }} />;
  if (open) return <StartFile brand={open === 'blank' ? null : open} onCancel={() => setOpen(null)} onDone={(r) => { setOpen(null); setResult(r); }} />;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="font-semibold text-slate-900">{tl('New products', 'Productos nuevos')}</h3>
          <p className="mt-1 text-sm text-slate-600">
            {tl('Products in QuickBooks with no compliance file yet. Start one and Lola lists every step and writes to the supplier.',
              'Productos en QuickBooks sin expediente. Abra uno y Lola enumera cada paso y le escribe al suplidor.')}
          </p>
        </div>
        {canEdit && <button type="button" className={PRIMARY} onClick={() => setOpen('blank')}>{tl('Add a product', 'Agregar producto')}</button>}
      </div>
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
      {!brands && <p className="text-sm text-slate-600">{tl('Reading products from QuickBooks…', 'Leyendo productos de QuickBooks…')}</p>}
      {brands && brands.length === 0 && !error && <p className="text-sm text-slate-600">{tl('Every product has a file.', 'Todos los productos tienen expediente.')}</p>}
      <ul className="divide-y divide-slate-200">
        {(brands ?? []).map((b) => (
          <li key={b.brand} className="flex flex-wrap items-center justify-between gap-2 py-3 text-sm">
            <div className="min-w-0"><p className="font-medium text-slate-900">{b.brand}</p>
              <p className="text-slate-600">{b.products.slice(0, 3).map((p) => p.name).join(', ')}{b.products.length > 3 ? ` +${b.products.length - 3}` : ''}</p></div>
            {canEdit && (
              <div className="flex gap-2">
                <button type="button" className={SECONDARY} onClick={() => void skip(b)}>{tl('Already registered', 'Ya está registrado')}</button>
                <button type="button" className={PRIMARY} onClick={() => setOpen(b)}>{tl('Start file', 'Abrir expediente')}</button>
              </div>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}
