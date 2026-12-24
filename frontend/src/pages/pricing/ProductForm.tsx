import { useState, type FormEvent } from 'react';
import { errorText, pricingDesk, TAX_CLASSES, type CardFields, type Product, type TaxClass } from '../../lib/pricingDesk';
import { btn, btnLight, Field, input, Notice } from './ui';

type Draft = Record<string, string>;
const TEXT = ['name', 'brand', 'supplier_ref', 'tax_class', 'abv_pct', 'bottle_ml', 'origin_country', 'fob_per_case', 'freight_per_case',
  'other_cost_per_case', 'shipment_cases', 'sell_price_per_case'] as const;

const blank = (product?: Product): Draft => Object.fromEntries([
  ['sku', product?.sku ?? ''], ...TEXT.map((k) => [k, product?.[k] ?? '']),
  ['bottles_per_case', product?.bottles_per_case?.toString() ?? ''], ['qb_unit', product?.qb_unit ?? 'case'],
]);

/** Add one product, or change one. Only FOB is needed for the price math once the details are in. */
export function ProductForm({ product, countries, onDone, onCancel }: {
  product?: Product; countries: { code: string; name: string }[]; onDone: (message: string) => void; onCancel: () => void;
}) {
  const [draft, setDraft] = useState<Draft>(() => blank(product));
  const [agreement, setAgreement] = useState(product?.trade_agreement ?? false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const set = (key: string) => (event: { target: { value: string } }) => setDraft((d) => ({ ...d, [key]: event.target.value }));

  const save = async (event: FormEvent) => {
    event.preventDefault();
    setSaving(true); setError(null);
    const start = blank(product);
    // Send only what changed, so nothing else can be overwritten.
    const body: Record<string, unknown> = { sku: draft.sku.trim() };
    [...TEXT, 'qb_unit'].forEach((k) => { if (!product || draft[k] !== start[k]) body[k] = draft[k].trim() || null; });
    if (!product || draft.bottles_per_case !== start.bottles_per_case) body.bottles_per_case = draft.bottles_per_case ? Number(draft.bottles_per_case) : null;
    if (!product || agreement !== product.trade_agreement) body.trade_agreement = agreement;
    try {
      const result = await pricingDesk.saveProduct(body as unknown as CardFields & { sku: string });
      onDone(result.missing.length ? `Saved. Still missing: ${result.missing.join(', ')}.` : 'Saved. The cost is ready.');
    } catch (err) {
      setError(errorText(err));
    } finally {
      setSaving(false);
    }
  };

  const money = { inputMode: 'decimal' as const, pattern: '[0-9]{1,9}(\\.[0-9]{1,6})?', title: 'Numbers only, for example 40.50' };
  return (
    <form onSubmit={save} className="space-y-4 rounded-xl border border-slate-200 bg-slate-50 p-4" aria-label={product ? `Change ${product.name}` : 'Add a product'}>
      <h3 className="text-sm font-semibold text-slate-900">{product ? `Change ${product.name}` : 'Add a product'}</h3>
      <Notice error={error} />
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Field label="Product code (SKU)"><input required className={`${input} w-full`} value={draft.sku} onChange={set('sku')} disabled={Boolean(product)} maxLength={120} /></Field>
        <Field label="Product name"><input required className={`${input} w-full`} value={draft.name} onChange={set('name')} maxLength={200} /></Field>
        <Field label="Brand"><input className={`${input} w-full`} value={draft.brand} onChange={set('brand')} maxLength={80} /></Field>
        <Field label="Supplier"><input className={`${input} w-full`} value={draft.supplier_ref} onChange={set('supplier_ref')} maxLength={120} /></Field>
        <Field label="FOB price per case ($)"><input className={`${input} w-full`} value={draft.fob_per_case} onChange={set('fob_per_case')} {...money} /></Field>
        <Field label="Type">
          <select className={`${input} w-full`} value={draft.tax_class} onChange={set('tax_class')}>
            <option value="">Choose</option>
            {(Object.keys(TAX_CLASSES) as TaxClass[]).map((k) => <option key={k} value={k}>{TAX_CLASSES[k]}</option>)}
          </select>
        </Field>
        <Field label="Country of origin">
          <select className={`${input} w-full`} value={draft.origin_country} onChange={set('origin_country')}>
            <option value="">Choose</option>
            {countries.map((c) => <option key={c.code} value={c.code}>{c.name}</option>)}
          </select>
        </Field>
        <Field label="Alcohol %"><input className={`${input} w-full`} value={draft.abv_pct} onChange={set('abv_pct')} {...money} /></Field>
        <Field label="Bottle size (ml)"><input className={`${input} w-full`} value={draft.bottle_ml} onChange={set('bottle_ml')} {...money} /></Field>
        <Field label="Bottles per case"><input className={`${input} w-full`} type="number" min={1} max={1000} value={draft.bottles_per_case} onChange={set('bottles_per_case')} /></Field>
        <Field label="Current selling price per case ($)"><input className={`${input} w-full`} value={draft.sell_price_per_case} onChange={set('sell_price_per_case')} disabled={product?.has_approved_price} {...money} /></Field>
        <Field label="QuickBooks sells it by the">
          <select className={`${input} w-full`} value={draft.qb_unit} onChange={set('qb_unit')}><option value="case">Case</option><option value="bottle">Bottle</option></select>
        </Field>
      </div>
      <details className="text-sm text-slate-700">
        <summary className="cursor-pointer font-medium">More costs (blank uses your company default)</summary>
        <div className="mt-3 grid gap-3 sm:grid-cols-3">
          <Field label="Freight per case ($)"><input className={`${input} w-full`} value={draft.freight_per_case} onChange={set('freight_per_case')} {...money} /></Field>
          <Field label="Broker and other costs per case ($)"><input className={`${input} w-full`} value={draft.other_cost_per_case} onChange={set('other_cost_per_case')} {...money} /></Field>
          <Field label="Usual cases per shipment"><input className={`${input} w-full`} value={draft.shipment_cases} onChange={set('shipment_cases')} {...money} /></Field>
        </div>
        <label className="mt-3 flex items-start gap-2 text-xs">
          <input type="checkbox" className="mt-0.5" checked={agreement} onChange={(e) => setAgreement(e.target.checked)} />
          My customs broker claims a trade agreement for this product, so the normal duty is free. Extra tariffs can still apply.
        </label>
      </details>
      <div className="flex gap-2">
        <button type="submit" className={btn} disabled={saving}>{saving ? 'Saving…' : 'Save product'}</button>
        <button type="button" className={btnLight} onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}
