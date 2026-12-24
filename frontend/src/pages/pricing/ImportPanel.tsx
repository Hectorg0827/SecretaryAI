import { useState } from 'react';
import { errorText, IMPORT_FIELDS, pricingDesk, TAX_CLASSES, type ImportPreview, type ImportRow, type TaxClass } from '../../lib/pricingDesk';
import { downloadText } from '../insights/brandPortfolio';
import { btn, btnLight, cell, Grid, input, Notice, row, Tag } from './ui';

const LABEL: Record<string, string> = {
  sku: 'Code', name: 'Name', brand: 'Brand', supplier_ref: 'Supplier', tax_class: 'Type', abv_pct: 'Alcohol %', bottle_ml: 'Bottle size',
  bottles_per_case: 'Bottles per case', origin_country: 'Country', fob_per_case: 'FOB per case', freight_per_case: 'Freight', sell_price_per_case: 'Price',
  unit_cost: 'Cost', fob_per_bottle: 'FOB per bottle', price_per_bottle: 'Price per bottle', unit_price: 'Unit price',
};
const SHOWN = ['tax_class', 'abv_pct', 'bottle_ml', 'bottles_per_case', 'origin_country', 'fob_per_case', 'sell_price_per_case'] as const;
const PAGE = 50;

/** Bring in many products at once: QuickBooks, a file, or cells pasted from Excel. Always a preview first. */
export function ImportPanel({ onDone, onCancel }: { onDone: (message: string) => void; onCancel: () => void }) {
  const [preview, setPreview] = useState<ImportPreview | null>(null);
  const [skip, setSkip] = useState<Set<string>>(new Set());
  const [useCost, setUseCost] = useState(false);
  const [text, setText] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [page, setPage] = useState(0);

  const read = async (label: string, call: () => Promise<ImportPreview>) => {
    setBusy(label); setError(null);
    try {
      setPreview(await call()); setSkip(new Set()); setPage(0); setUseCost(false);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(null);
    }
  };
  const costGuess = (r: ImportRow) => Boolean(r.guessed.fob_per_case?.startsWith('cost column'));
  const chosen = preview?.rows.filter((r) => r.status !== 'same' && !skip.has(r.sku)) ?? [];
  const save = async () => {
    setBusy('save'); setError(null);
    try {
      const rows = chosen.map((r) => Object.fromEntries(IMPORT_FIELDS
        .filter((k) => r[k as keyof ImportRow] != null && r[k as keyof ImportRow] !== '' && !(k === 'fob_per_case' && costGuess(r) && !useCost))
        .map((k) => [k, r[k as keyof ImportRow]])));
      const result = await pricingDesk.importSave(rows);
      const kept = result.kept_approved_price.length;
      onDone(`${result.saved} products saved.${kept ? ` ${kept} kept their approved price.` : ''}`);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(null);
    }
  };
  const show = (r: ImportRow, key: typeof SHOWN[number]) => {
    const value = r[key];
    if (value == null || value === '') return <span className="text-amber-400">missing</span>;
    const plain = key === 'tax_class' ? TAX_CLASSES[value as TaxClass] : String(value);
    return <span className={r.guessed[key] ? 'underline decoration-dotted' : ''} title={r.guessed[key] ? `Read from the ${r.guessed[key]}` : undefined}>{plain}</span>;
  };

  if (!preview) {
    return (
      <div className="space-y-4 rounded-xl border border-slate-200 bg-slate-50 p-4">
        <div className="flex items-center"><h3 className="text-sm font-semibold text-slate-900">Bring in your products</h3>
          <button type="button" className={`${btnLight} ml-auto`} onClick={onCancel}>Close</button></div>
        <Notice error={error} />
        <div className="grid gap-3 md:grid-cols-3">
          <div className="space-y-2 rounded-lg border border-slate-200 bg-white p-3">
            <h4 className="text-sm font-semibold text-slate-900">From QuickBooks</h4>
            <p className="text-xs text-slate-600">Reads your products, costs and prices. Sizes and packs are read from the names.</p>
            <button type="button" className={btn} disabled={busy !== null} onClick={() => read('qb', pricingDesk.importQuickBooks)}>{busy === 'qb' ? 'Reading…' : 'Read QuickBooks'}</button>
          </div>
          <div className="space-y-2 rounded-lg border border-slate-200 bg-white p-3">
            <h4 className="text-sm font-semibold text-slate-900">From Excel or CSV</h4>
            <p className="text-xs text-slate-600">Use the file you already have, in English or Spanish. Columns are matched for you.</p>
            <input type="file" aria-label="Excel or CSV file" accept=".xlsx,.xlsm,.csv,.txt,.tsv" className="block w-full text-xs text-slate-700" disabled={busy !== null}
              onChange={(e) => { const file = e.target.files?.[0]; e.target.value = ''; if (file) void read('file', () => pricingDesk.importFile(file)); }} />
            <button type="button" className="text-xs text-slate-600 underline"
              onClick={() => pricingDesk.template().then((t) => downloadText(t.filename, t.csv, 'text/csv')).catch((e) => setError(errorText(e)))}>
              Starting from zero? Download an empty list
            </button>
          </div>
          <div className="space-y-2 rounded-lg border border-slate-200 bg-white p-3">
            <h4 className="text-sm font-semibold text-slate-900">Paste from a spreadsheet</h4>
            <textarea aria-label="Pasted cells" rows={3} className={`${input} w-full`} value={text} onChange={(e) => setText(e.target.value)} placeholder="Copy the cells, with the column titles, and paste here" />
            <button type="button" className={btn} disabled={busy !== null || !text.trim()} onClick={() => read('text', () => pricingDesk.importText(text))}>Read these cells</button>
          </div>
        </div>
        {busy === 'file' && <p role="status" className="text-sm text-slate-600">Reading the file…</p>}
      </div>
    );
  }

  const { summary } = preview;
  const pages = Math.max(1, Math.ceil(preview.rows.length / PAGE));
  return (
    <div className="space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-4">
      <h3 className="text-sm font-semibold text-slate-900">Check before saving</h3>
      <Notice error={error} />
      <p className="text-sm text-slate-700">
        {summary.new} new, {summary.changed} changed, {summary.same} the same{summary.skipped ? `, ${summary.skipped} skipped` : ''}. {summary.incomplete} still miss a detail; you can save them now and finish later.
      </p>
      <p className="text-xs text-slate-600">Columns matched: {Object.entries(preview.columns).map(([k, v]) => `${v} → ${LABEL[k] ?? k}`).join(', ')}. Dotted underline means the value was read from the product name or worked out.</p>
      {preview.rows.some(costGuess) && (
        <label className="flex items-start gap-2 rounded-lg border border-amber-500/50 bg-slate-50 p-3 text-sm text-slate-800">
          <input type="checkbox" className="mt-1" checked={useCost} onChange={(e) => setUseCost(e.target.checked)} />
          <span>The cost column is my <strong>FOB price per case</strong>. Leave this off if it already includes freight or tax, or is per bottle; the FOB will stay blank.</span>
        </label>
      )}
      <Grid head={['', 'Product', ...SHOWN.map((k) => LABEL[k]), '']}>
        {preview.rows.slice(page * PAGE, page * PAGE + PAGE).map((r) => (
          <tr key={r.sku} className={row}>
            <td className={cell}><input type="checkbox" aria-label={`Include ${r.name}`} disabled={r.status === 'same'} checked={r.status !== 'same' && !skip.has(r.sku)}
              onChange={() => setSkip((s) => { const next = new Set(s); if (!next.delete(r.sku)) next.add(r.sku); return next; })} /></td>
            <td className={cell}><div className="font-medium">{r.name}</div><div className="text-xs text-slate-500">{r.sku}</div></td>
            {SHOWN.map((k) => <td key={k} className={cell}>{k === 'fob_per_case' && costGuess(r) && !useCost ? <span className="text-slate-500">left blank</span> : show(r, k)}</td>)}
            <td className={cell}>
              <Tag tone={r.status === 'new' ? 'green' : r.status === 'changed' ? 'amber' : 'slate'}>{r.status === 'new' ? 'New' : r.status === 'changed' ? 'Changed' : 'Same'}</Tag>
              {r.changes.map((c) => <div key={c.field} className="mt-1 text-xs text-slate-600">{LABEL[c.field]}: {c.from ?? 'blank'} → {c.to}</div>)}
            </td>
          </tr>
        ))}
      </Grid>
      {pages > 1 && (
        <div className="flex items-center gap-2 text-xs text-slate-600">
          <button type="button" className={btnLight} disabled={page === 0} onClick={() => setPage(page - 1)}>Previous</button>
          Page {page + 1} of {pages}
          <button type="button" className={btnLight} disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>Next</button>
        </div>
      )}
      {preview.skipped.length > 0 && <p className="text-xs text-amber-400">Skipped: {preview.skipped.slice(0, 5).map((s) => `row ${s.row} (${s.reason})`).join('; ')}{preview.skipped.length > 5 ? ` and ${preview.skipped.length - 5} more` : ''}</p>}
      <div className="flex gap-2">
        <button type="button" className={btn} disabled={busy !== null || chosen.length === 0} onClick={save}>{busy === 'save' ? 'Saving…' : `Save ${chosen.length} products`}</button>
        <button type="button" className={btnLight} onClick={() => setPreview(null)}>Back</button>
      </div>
    </div>
  );
}
