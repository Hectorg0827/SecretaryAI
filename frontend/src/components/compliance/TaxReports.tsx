import { useCallback, useEffect, useState } from 'react';
import {
  complianceDepartmentApi as dept, type TaxClass, type TaxPeriod, type TaxProduct, type TaxReport, type TaxState,
} from '../../lib/complianceDepartmentApi';
import { tl } from '../../lib/i18n';
import { classLabels, errorText, INPUT, PLACES, PRIMARY, SECONDARY } from './shared';

function csvOf(report: TaxReport): string {
  const cell = (v: unknown) => {
    let text = v == null ? '' : String(v);
    // A product name must never run as a spreadsheet formula.
    if (/^[=+\-@\t\r]/.test(text) && Number.isNaN(Number(text))) text = `'${text}`;
    return `"${text.replace(/"/g, '""')}"`;
  };
  const head = ['Code', 'Product', 'Type', 'Bottles', 'Alcohol %', 'Gallons', 'Liters', 'Area', 'Rate', 'Rate unit', 'City tax', 'Tax'];
  const rows = report.lines.map((l) => [l.sku, l.description, l.product_category, l.units, l.abv_pct, l.wine_gallons, l.liters, l.area,
    l.rate, l.rate_unit, l.city_tax, l.tax_due]);
  return [['DRAFT for review. Not filed.'], head, ...rows, ['TOTAL', '', '', '', '', '', '', '', '', '', '', report.grand_total_tax_due ?? 'Not finished']]
    .map((r) => r.map(cell).join(',')).join('\r\n');
}

function statusText(status: string): string {
  return ({
    draft: tl('Draft', 'Borrador'), ready_for_review: tl('Ready to review', 'Listo para revisar'),
    approved_for_manual_filing: tl('Approved, not filed yet', 'Aprobado, falta presentarlo'),
    filed_externally: tl('Filed', 'Presentado'), void: tl('Replaced', 'Reemplazado'),
  } as Record<string, string>)[status] ?? status;
}

function ReportView({ report, canApprove, onChange, onFixProducts }: {
  report: TaxReport; canApprove: boolean; onChange: (r: TaxReport) => void; onFixProducts: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [reference, setReference] = useState('');
  const move = async (status: string) => {
    setBusy(true);
    setError('');
    try {
      const saved = await dept.taxReportStatus(report.id, { status, ...(status === 'filed_externally' ? { external_reference: reference.trim() } : {}) });
      onChange({ ...report, ...saved });
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  const download = () => {
    const url = URL.createObjectURL(new Blob([csvOf(report)], { type: 'text/csv;charset=utf-8' }));
    const link = document.createElement('a');
    link.href = url;
    link.download = `${report.jurisdiction_code}-alcohol-tax-${report.period_end}.csv`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  const messages = [...new Set(report.blockers.map((b) => b.message ?? b.reason.replace(/_/g, ' ')))];
  return (
    <section className="space-y-3 rounded-xl border border-slate-200 bg-white p-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h4 className="font-semibold text-slate-900">
          {PLACES[report.jurisdiction_code]} · {report.period_start} {tl('to', 'a')} {report.period_end}
        </h4>
        <span className="text-sm text-slate-600">{statusText(report.status)}</span>
      </div>
      {report.grand_total_tax_due !== null
        ? <p className="text-2xl font-semibold tabular-nums text-slate-900">${report.grand_total_tax_due}</p>
        : (
          <div className="rounded-lg bg-amber-50 p-3 text-sm text-amber-900">
            <p className="font-medium">{tl('Fix these before the tax can be calculated:', 'Corrija esto para poder calcular el impuesto:')}</p>
            <ul className="mt-1 list-disc space-y-1 pl-5">{messages.map((m) => <li key={m}>{m}</li>)}</ul>
            {report.blockers.some((b) => b.reason === 'product_details_missing') && (
              <button type="button" className={`${SECONDARY} mt-2`} onClick={onFixProducts}>{tl('Add product details', 'Agregar datos de productos')}</button>
            )}
          </div>
        )}
      {report.lines.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[36rem] text-sm">
            <thead><tr className="border-b border-slate-200 text-left text-xs text-slate-500">
              <th className="py-1 pr-3">{tl('Product', 'Producto')}</th><th className="pr-3 text-right">{tl('Bottles', 'Botellas')}</th>
              <th className="pr-3 text-right">{tl('Gallons', 'Galones')}</th><th className="pr-3">{tl('Area', 'Zona')}</th>
              <th className="text-right">{tl('Tax', 'Impuesto')}</th>
            </tr></thead>
            <tbody>{report.lines.map((l, i) => (
              <tr key={`${l.sku}-${l.area}-${i}`} className="border-b border-slate-100">
                <td className="py-1 pr-3">{l.description}</td><td className="pr-3 text-right tabular-nums">{l.units}</td>
                <td className="pr-3 text-right tabular-nums">{l.wine_gallons}</td><td className="pr-3">{l.area}</td>
                <td className="text-right tabular-nums">{l.tax_due === null ? '—' : `$${l.tax_due}`}</td>
              </tr>))}
            </tbody>
          </table>
        </div>
      )}
      <p className="text-xs text-slate-500">
        {tl('Lion BI never files. Check the totals against the official form, and take out sales the state does not tax, such as sales to other wholesalers.',
          'Lion BI nunca presenta el reporte. Compare los totales con el formulario oficial y quite las ventas que el estado no grava, como las ventas a otros mayoristas.')}
      </p>
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
      <div className="flex flex-wrap items-end gap-2">
        <button type="button" className={SECONDARY} onClick={download}>{tl('Download for Excel', 'Descargar para Excel')}</button>
        {report.status === 'draft' && report.blockers.length === 0 && (
          <button type="button" className={PRIMARY} disabled={busy} onClick={() => void move('ready_for_review')}>{tl('Send for approval', 'Enviar para aprobación')}</button>
        )}
        {report.status === 'ready_for_review' && canApprove && (
          <button type="button" className={PRIMARY} disabled={busy} onClick={() => void move('approved_for_manual_filing')}>{tl('Approve', 'Aprobar')}</button>
        )}
        {report.status === 'approved_for_manual_filing' && canApprove && (
          <>
            <label className="text-xs font-medium text-slate-700">{tl('Confirmation number from the state', 'Número de confirmación del estado')}
              <input className={INPUT} value={reference} maxLength={200} onChange={(e) => setReference(e.target.value)} />
            </label>
            <button type="button" className={PRIMARY} disabled={busy || !reference.trim()} onClick={() => void move('filed_externally')}>{tl('I filed it', 'Ya lo presenté')}</button>
          </>
        )}
      </div>
    </section>
  );
}

type Draft = { tax_class: string; abv_pct: string; bottle_ml: string; bottles_per_case: string; sold_by: 'case' | 'bottle' };

function toDraft(p: TaxProduct): Draft {
  return {
    tax_class: p.tax_class ?? p.guess.tax_class ?? '', abv_pct: p.abv_pct ?? p.guess.abv_pct ?? '', bottle_ml: p.bottle_ml ?? p.guess.bottle_ml ?? '',
    bottles_per_case: p.bottles_per_case ?? p.guess.bottles_per_case ?? '', sold_by: p.sold_by,
  };
}

const complete = (d: Draft) => d.tax_class === 'non_alcoholic'
  || (d.tax_class !== '' && [d.abv_pct, d.bottle_ml].every((v) => /^\d{1,6}(\.\d{1,3})?$/.test(v)) && /^[1-9]\d{0,2}$/.test(d.bottles_per_case));

function ProductDetails({ onDone }: { onDone: () => void }) {
  const [products, setProducts] = useState<TaxProduct[] | null>(null);
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const [onlyMissing, setOnlyMissing] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const load = useCallback(() => {
    dept.taxProducts().then((r) => {
      setProducts(r.products);
      setDrafts(Object.fromEntries(r.products.map((p) => [p.item_id, toDraft(p)])));
      setChecked(new Set());
    }).catch((e) => setError(errorText(e)));
  }, []);
  useEffect(load, [load]);
  if (error && !products) return <p role="alert" className="text-sm text-red-700">{error}</p>;
  if (!products) return <p className="text-sm text-slate-600">{tl('Reading products from QuickBooks…', 'Leyendo productos de QuickBooks…')}</p>;
  const rows = products.filter((p) => !onlyMissing || p.missing.length > 0);
  const labels = classLabels();
  const edit = (id: string, change: Partial<Draft>) => {
    setDrafts((d) => ({ ...d, [id]: { ...d[id], ...change } }));
    setChecked((c) => new Set(c).add(id));
  };
  const ready = [...checked].filter((id) => complete(drafts[id]));
  const save = async () => {
    setBusy(true);
    setError('');
    try {
      await dept.saveTaxProducts(ready.slice(0, 500).map((id) => {
        const d = drafts[id];
        return {
          item_id: id, tax_class: d.tax_class as TaxClass, sold_by: d.sold_by,
          ...(d.abv_pct ? { abv_pct: d.abv_pct } : {}), ...(d.bottle_ml ? { bottle_ml: d.bottle_ml } : {}),
          ...(d.bottles_per_case ? { bottles_per_case: Number(d.bottles_per_case) } : {}),
        };
      }));
      load();
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  const small = 'w-20 rounded border border-slate-300 px-2 py-1 text-sm';
  return (
    <section className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="font-semibold text-slate-900">{tl('Product details for taxes', 'Datos de productos para impuestos')}</h4>
        <button type="button" className={SECONDARY} onClick={onDone}>{tl('Back to reports', 'Volver a los reportes')}</button>
      </div>
      <p className="text-sm text-slate-600">
        {tl('Shaded values were guessed from the product name. Check each one against the label, tick the box, then save.',
          'Los valores sombreados se tomaron del nombre del producto. Compare cada uno con la etiqueta, marque la casilla y guarde.')}
      </p>
      <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={onlyMissing} onChange={(e) => setOnlyMissing(e.target.checked)} />
        {tl('Show only products with something missing', 'Mostrar solo productos con datos faltantes')}
      </label>
      {rows.length === 0 && <p className="text-sm text-green-800">{tl('Every product is ready.', 'Todos los productos están listos.')}</p>}
      <div className="overflow-x-auto">
        <table className="w-full min-w-[52rem] text-sm">
          <thead><tr className="border-b border-slate-200 text-left text-xs text-slate-500">
            <th className="py-1 pr-2">{tl('Checked', 'Revisado')}</th><th className="pr-2">{tl('Product', 'Producto')}</th><th className="pr-2">{tl('Type', 'Tipo')}</th>
            <th className="pr-2">{tl('Alcohol %', 'Alcohol %')}</th><th className="pr-2">{tl('Bottle ml', 'Botella ml')}</th>
            <th className="pr-2">{tl('Per case', 'Por caja')}</th><th>{tl('QuickBooks counts by', 'QuickBooks cuenta por')}</th>
          </tr></thead>
          <tbody>{rows.map((p) => {
            const d = drafts[p.item_id];
            const blue = (k: keyof TaxProduct['guess']) => (p[k] === null && p.guess[k] === d[k] ? { backgroundColor: '#dbeafe' } : undefined);
            const off = d.tax_class === 'non_alcoholic';
            return (
              <tr key={p.item_id} className="border-b border-slate-100">
                <td className="py-1.5 pr-2"><input type="checkbox" aria-label={`${tl('Checked', 'Revisado')} ${p.name}`} disabled={!complete(d)}
                  checked={checked.has(p.item_id) && complete(d)}
                  onChange={(e) => setChecked((c) => { const n = new Set(c); if (e.target.checked) n.add(p.item_id); else n.delete(p.item_id); return n; })} /></td>
                <td className="pr-2">{p.name}</td>
                <td className="pr-2"><select aria-label={`${tl('Type', 'Tipo')} ${p.name}`} className="rounded border border-slate-300 px-2 py-1" style={blue('tax_class')} value={d.tax_class}
                  onChange={(e) => edit(p.item_id, { tax_class: e.target.value })}>
                  <option value="">{tl('Choose', 'Elija')}</option>
                  {Object.entries(labels).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                </select></td>
                {(['abv_pct', 'bottle_ml', 'bottles_per_case'] as const).map((k) => (
                  <td key={k} className="pr-2"><input inputMode="decimal" aria-label={`${k} ${p.name}`} className={small} style={blue(k)} disabled={off} value={off ? '' : d[k]}
                    onChange={(e) => edit(p.item_id, { [k]: e.target.value.trim() })} /></td>
                ))}
                <td><select aria-label={`${tl('Counted by', 'Se cuenta por')} ${p.name}`} className="rounded border border-slate-300 px-2 py-1" value={d.sold_by}
                  onChange={(e) => edit(p.item_id, { sold_by: e.target.value as 'case' | 'bottle' })}>
                  <option value="case">{tl('Case', 'Caja')}</option><option value="bottle">{tl('Bottle', 'Botella')}</option>
                </select></td>
              </tr>);
          })}</tbody>
        </table>
      </div>
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
      <button type="button" className={PRIMARY} disabled={busy || ready.length === 0} onClick={() => void save()}>
        {tl('Save', 'Guardar')} {ready.length > 0 ? `(${ready.length})` : ''}
      </button>
    </section>
  );
}

export function TaxReports({ canApprove, canEdit }: { canApprove: boolean; canEdit: boolean }) {
  const [periods, setPeriods] = useState<TaxPeriod[] | null>(null);
  const [report, setReport] = useState<TaxReport | null>(null);
  const [products, setProducts] = useState(false);
  const [busy, setBusy] = useState<TaxState | null>(null);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const load = useCallback(() => { dept.taxPeriods().then((r) => setPeriods(r.periods)).catch((e) => setError(errorText(e))); }, []);
  useEffect(load, [load]);
  const run = async (state: TaxState, call: () => Promise<void>) => {
    setBusy(state);
    setError('');
    setMessage('');
    try { await call(); load(); } catch (e) { setError(errorText(e)); } finally { setBusy(null); }
  };
  if (products) return <ProductDetails onDone={() => setProducts(false)} />;
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="font-semibold text-slate-900">{tl('Alcohol tax reports', 'Reportes de impuestos de alcohol')}</h3>
          <p className="mt-1 text-sm text-slate-600">
            {tl('Built from your QuickBooks sales. You review the numbers and file with the state.',
              'Se preparan con sus ventas de QuickBooks. Usted revisa los números y los presenta al estado.')}
          </p>
        </div>
        <button type="button" className={SECONDARY} onClick={() => setProducts(true)}>{tl('Product details', 'Datos de productos')}</button>
      </div>
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
      {message && <p role="status" className="text-sm text-slate-700">{message}</p>}
      <ul className="divide-y divide-slate-200 rounded-xl border border-slate-200 bg-white">
        {(periods ?? []).map((p) => (
          <li key={p.state} className="flex flex-wrap items-center justify-between gap-3 p-4">
            <div>
              <p className="text-sm font-medium text-slate-900">{PLACES[`US-${p.state}`]} · {p.period_start} {tl('to', 'a')} {p.period_end}</p>
              <p className="text-sm text-slate-600">
                {p.due_on ? `${tl('Due', 'Vence')} ${p.due_on}` : tl('Confirm the due date under Rules to confirm', 'Confirme la fecha en Reglas por confirmar')}
                {p.report_status && ` · ${statusText(p.report_status)}`}
              </p>
            </div>
            <div className="flex gap-2">
              {p.report_id && (
                <button type="button" className={SECONDARY} disabled={busy !== null}
                  onClick={() => void run(p.state, async () => setReport(await dept.taxReport(p.report_id as string)))}>{tl('Open', 'Abrir')}</button>
              )}
              {canEdit && (!p.report_status || p.report_status === 'draft') && (
                <button type="button" className={PRIMARY} disabled={busy !== null}
                  onClick={() => void run(p.state, async () => {
                    const r = await dept.taxFromQuickBooks(p.state);
                    setReport(r.report);
                    if (!r.report) setMessage(r.message ?? '');
                  })}>
                  {busy === p.state ? tl('Reading QuickBooks…', 'Leyendo QuickBooks…') : p.report_id ? tl('Build again', 'Preparar de nuevo') : tl('Build report', 'Preparar reporte')}
                </button>
              )}
            </div>
          </li>
        ))}
      </ul>
      {report && <ReportView key={report.id} report={report} canApprove={canApprove} onFixProducts={() => setProducts(true)}
        onChange={(r) => { setReport(r); load(); }} />}
    </div>
  );
}
