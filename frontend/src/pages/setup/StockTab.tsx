import { useCallback, useEffect, useState } from 'react';
import { companySetup, errorText, readProducts, type StockProduct, type StockUnit, type Warehouse } from '../../lib/companySetup';
import { btn, btnLight, cell, Field, Grid, input, Notice, Panel, row } from '../pricing/ui';

const UNIT: Record<StockUnit, string> = { case: 'Case', unit: 'Single unit', pallet: 'Pallet' };

function WarehouseRow({ w, onDone, onError }: { w: Warehouse; onDone: (m: string) => void; onError: (e: unknown) => void }) {
  const [name, setName] = useState(w.name);
  return (
    <tr className={row}><td className={cell}>{w.code}</td><td className={cell}><input aria-label={`Name of ${w.code}`} className={input} maxLength={120} value={name} onChange={(e) => setName(e.target.value)} /></td>
      <td className={cell}>{name.trim() && name !== w.name && <button type="button" className={btnLight} onClick={() => companySetup.renameWarehouse(w.id, name).then(() => onDone('Name saved.')).catch(onError)}>Save name</button>}</td></tr>
  );
}

export function StockTab() {
  const [data, setData] = useState<{ warehouses: Warehouse[]; products: StockProduct[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [w, setW] = useState({ code: '', name: '' });
  const [p, setP] = useState<StockProduct>({ sku: '', product_name: '', base_unit: 'case', qb_item_id: null });
  const [text, setText] = useState('');
  const [preview, setPreview] = useState<{ products: StockProduct[]; notes: string[] } | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => { companySetup.stock().then(setData).catch((e) => setError(errorText(e))); }, []);
  useEffect(() => { load(); }, [load]);
  const done = (m: string) => { setMessage(m); setError(null); load(); };
  const fail = (e: unknown) => { setError(errorText(e)); setMessage(null); };
  const quickBooks = () => {
    setBusy(true);
    companySetup.fromQuickBooks().then((r) => { setError(null); setPreview({ products: r.products, notes: [...(r.left_out ? [`${r.left_out} QuickBooks products were left out because their code is blank or repeated.`] : []), ...(r.more ? [`${r.more} more will show after you save these.`] : [])] }); }).catch(fail).finally(() => setBusy(false));
  };
  const unit = (value: StockUnit, onChange: (u: StockUnit) => void, label: string) => <select aria-label={label} className={input} value={value} onChange={(e) => onChange(e.target.value as StockUnit)}>{(Object.keys(UNIT) as StockUnit[]).map((u) => <option key={u} value={u}>{UNIT[u]}</option>)}</select>;
  return (
    <div className="space-y-4">
      <Notice error={error} message={message} />
      <Panel title="Warehouses">
        {data && data.warehouses.length > 0 && <Grid head={['Code', 'Name', '']}>{data.warehouses.map((x) => <WarehouseRow key={`${x.id}-${x.name}`} w={x} onDone={done} onError={fail} />)}</Grid>}
        <form className="mt-3 flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); companySetup.addWarehouse(w.code, w.name).then(() => { setW({ code: '', name: '' }); done('Warehouse added.'); }).catch(fail); }}>
          <Field label="Short code"><input required maxLength={20} className={`${input} w-28`} placeholder="BX1" value={w.code} onChange={(e) => setW({ ...w, code: e.target.value })} /></Field>
          <Field label="Name"><input required maxLength={120} className={input} placeholder="Bronx warehouse" value={w.name} onChange={(e) => setW({ ...w, name: e.target.value })} /></Field>
          <button type="submit" className={btn}>Add warehouse</button>
        </form>
      </Panel>
      <Panel title={`Products you count (${data?.products.length ?? '…'})`} actions={<button type="button" className={btnLight} disabled={busy} onClick={quickBooks}>{busy ? 'Reading QuickBooks…' : 'Bring them from QuickBooks'}</button>}>
        <div className="space-y-3">
          <p className="text-sm text-slate-700">Setting up a product here does not change any quantity. It lets the warehouse receive and count it.</p>
          <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); companySetup.saveProducts([p]).then(() => { setP({ sku: '', product_name: '', base_unit: 'case', qb_item_id: null }); done('Product added.'); }).catch(fail); }}>
            <Field label="Code (SKU)"><input required maxLength={120} className={input} value={p.sku} onChange={(e) => setP({ ...p, sku: e.target.value })} /></Field>
            <Field label="Product"><input required maxLength={200} className={input} value={p.product_name} onChange={(e) => setP({ ...p, product_name: e.target.value })} /></Field>
            <Field label="Counted by the">{unit(p.base_unit, (base_unit) => setP({ ...p, base_unit }), 'Counted by the')}</Field>
            <button type="submit" className={btn}>Add product</button>
          </form>
          <details><summary className="cursor-pointer text-sm font-medium text-slate-900">Paste many from Excel</summary>
            <p className="mt-2 text-xs text-slate-600">Three columns: code, name, and case, unit or pallet. The last one can be left out.</p>
            <textarea aria-label="Pasted products" rows={4} className={`${input} mt-1 w-full`} value={text} onChange={(e) => setText(e.target.value)} />
            <button type="button" className={btnLight} disabled={!text.trim()} onClick={() => { const r = readProducts(text); setPreview({ products: r.products, notes: r.problems }); }}>Check them</button>
          </details>
          {preview && (
            <div className="space-y-2 rounded-xl border border-slate-200 bg-slate-50 p-3">
              {preview.notes.map((n) => <p key={n} className="text-xs text-amber-400">{n}</p>)}
              {preview.products.length === 0 ? <p className="text-sm text-slate-700">No new products.</p> : (
                <>
                  <p className="text-sm text-slate-700">{preview.products.length} products to add. Check how each one is counted; it cannot be changed later.</p>
                  <div className="max-h-80 overflow-auto"><Grid head={['Code', 'Product', 'Counted by the', '']}>{preview.products.map((x, i) => (
                    <tr key={x.sku} className={row}><td className={cell}>{x.sku}</td><td className={cell}>{x.product_name}</td><td className={cell}>{unit(x.base_unit, (base_unit) => setPreview({ ...preview, products: preview.products.map((y, j) => (j === i ? { ...y, base_unit } : y)) }), `Counted by the, ${x.sku}`)}</td>
                      <td className={cell}><button type="button" className="text-xs underline" onClick={() => setPreview({ ...preview, products: preview.products.filter((_, j) => j !== i) })}>Leave out</button></td></tr>))}</Grid></div>
                </>
              )}
              <div className="flex gap-2">{preview.products.length > 0 && <button type="button" className={btn} onClick={() => companySetup.saveProducts(preview.products).then((r) => { setPreview(null); setText(''); done(`${r.saved} products added.`); }).catch(fail)}>Add {preview.products.length} products</button>}
                <button type="button" className={btnLight} onClick={() => setPreview(null)}>Close</button></div>
            </div>
          )}
          {data && data.products.length > 0 && <div className="max-h-96 overflow-auto"><Grid head={['Code', 'Product', 'Counted by the', 'QuickBooks']}>{data.products.map((x) => <tr key={x.sku} className={row}><td className={cell}>{x.sku}</td><td className={cell}>{x.product_name}</td><td className={cell}>{UNIT[x.base_unit]}</td><td className={cell}>{x.qb_item_id ? 'Linked' : '—'}</td></tr>)}</Grid></div>}
        </div>
      </Panel>
    </div>
  );
}
