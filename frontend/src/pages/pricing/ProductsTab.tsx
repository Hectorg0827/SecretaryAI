import { Fragment, useCallback, useEffect, useState } from 'react';
import { errorText, pricingDesk, TAX_CLASSES, todayIso, usd, type CardFields, type Product, type ProductList, type SettingsResponse, type SyncResult, type TaxClass } from '../../lib/pricingDesk';
import { ImportPanel } from './ImportPanel';
import { ProductForm } from './ProductForm';
import { btn, btnLight, cell, Field, Grid, input, Notice, Panel, row, Tag } from './ui';

const SYNC: Record<Product['qb_sync_state'], { tone: 'green' | 'amber' | 'red' | 'slate'; text: string }> = {
  not_linked: { tone: 'slate', text: 'Not in QuickBooks' }, in_sync: { tone: 'green', text: 'In sync' }, to_quickbooks: { tone: 'amber', text: 'Waiting to send' },
  conflict: { tone: 'red', text: 'Different' }, failed: { tone: 'red', text: 'Not accepted' },
};

/** At least cents, and the smaller part only when there is one. */
const exact = (value: string) => `$${value.replace(/(\.\d{2}\d*?)0+$/, '$1')}`;

function CostBreakdown({ product }: { product: Product }) {
  const { cost } = product;
  if (!cost) return null;
  if (cost.missing_details.length) return <p className="text-sm text-amber-400">Add these details to see the cost: {cost.missing_details.join(', ')}.</p>;
  return (
    <div className="space-y-2">
      <table className="text-sm">
        <tbody>
          {cost.lines.map((l) => (
            <tr key={l.component}><td className="pr-6">{l.label}</td><td className="pr-6 text-right tabular-nums">{exact(l.amount)}</td>
              <td className="text-xs text-slate-500">{l.how}{l.source_url && <> · <a className="underline" href={l.source_url} target="_blank" rel="noreferrer">official source</a></>}</td></tr>
          ))}
          <tr className="border-t border-slate-300 font-semibold"><td className="pr-6">Total cost per case</td><td className="pr-6 text-right tabular-nums">{cost.total_per_case ? exact(cost.total_per_case) : 'Not complete'}</td><td /></tr>
        </tbody>
      </table>
      {cost.rates_needed.length > 0 && <p className="text-xs text-amber-400">Not confirmed yet: {cost.rates_needed.map((r) => r.what).join(', ')}. Confirm them on the Rates tab.</p>}
      {cost.notes.map((n) => <p key={n} className="text-xs text-slate-600">{n}</p>)}
    </div>
  );
}

function ProposePrice({ product, state, onDone }: { product: Product; state: string; onDone: (m: string) => void }) {
  const [price, setPrice] = useState('');
  const [from, setFrom] = useState(todayIso());
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const send = async () => {
    setBusy(true); setError(null);
    try {
      const r = await pricingDesk.propose({ sku: product.sku, market_code: state, channel: 'retail', wanted_from: from, reason: 'New price', ...(price ? { price } : {}) });
      onDone(`Price of ${usd(r.price)} sent for approval. It can start ${r.effective_from}${r.posting_due_on ? `; post it by ${r.posting_due_on}` : ''}.`);
    } catch (err) { setError(errorText(err)); setBusy(false); }
  };
  return (
    <div className="space-y-2">
      <Notice error={error} />
      <div className="flex flex-wrap items-end gap-2">
        <Field label={`New ${state} price per case ($)`}><input className={input} inputMode="decimal" value={price} onChange={(e) => setPrice(e.target.value)} placeholder="Blank uses your target margin" /></Field>
        <Field label="Start as soon as"><input type="date" className={input} value={from} min={todayIso()} onChange={(e) => setFrom(e.target.value)} /></Field>
        <button type="button" className={btn} disabled={busy} onClick={send}>Send for approval</button>
      </div>
    </div>
  );
}

function BulkEdit({ skus, countries, onDone }: { skus: string[]; countries: SettingsResponse['countries']; onDone: (m: string) => void }) {
  const [set, setSet] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const change = (k: string) => (e: { target: { value: string } }) => setSet((s) => ({ ...s, [k]: e.target.value }));
  const apply = async () => {
    const values = Object.fromEntries(Object.entries(set).filter(([, v]) => v.trim()).map(([k, v]) => [k, k === 'bottles_per_case' ? Number(v) : v.trim()]));
    try { onDone(`${(await pricingDesk.bulkEdit(skus, values as CardFields)).changed} products changed.`); } catch (err) { setError(errorText(err)); }
  };
  return (
    <div className="space-y-2 rounded-xl border border-slate-200 bg-slate-50 p-3">
      <p className="text-sm font-semibold text-slate-900">Set the same details on {skus.length} products</p>
      <Notice error={error} />
      <div className="flex flex-wrap items-end gap-2">
        <Field label="Type"><select className={input} value={set.tax_class ?? ''} onChange={change('tax_class')}><option value="">No change</option>{(Object.keys(TAX_CLASSES) as TaxClass[]).map((k) => <option key={k} value={k}>{TAX_CLASSES[k]}</option>)}</select></Field>
        <Field label="Country"><select className={input} value={set.origin_country ?? ''} onChange={change('origin_country')}><option value="">No change</option>{countries.map((c) => <option key={c.code} value={c.code}>{c.name}</option>)}</select></Field>
        {([['abv_pct', 'Alcohol %'], ['bottle_ml', 'Bottle ml'], ['bottles_per_case', 'Bottles per case'], ['fob_per_case', 'FOB per case'], ['freight_per_case', 'Freight per case'], ['supplier_ref', 'Supplier']] as const).map(([k, l]) => (
          <Field key={k} label={l}><input className={`${input} w-28`} value={set[k] ?? ''} onChange={change(k)} /></Field>
        ))}
        <button type="button" className={btn} disabled={!Object.values(set).some((v) => v.trim())} onClick={apply}>Apply</button>
      </div>
    </div>
  );
}

export function ProductsTab({ settings, onRates }: { settings: SettingsResponse | null; onRates: () => void }) {
  const [state, setState] = useState('NY');
  const [data, setData] = useState<ProductList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [mode, setMode] = useState<'add' | 'import' | null>(null);
  const [open, setOpen] = useState<{ sku: string; view: 'cost' | 'edit' | 'price' } | null>(null);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [filter, setFilter] = useState('');
  const [sync, setSync] = useState<SyncResult | null>(null);
  const [syncing, setSyncing] = useState(false);
  const countries = settings?.countries ?? [];

  const load = useCallback(() => {
    pricingDesk.products(state).then((r) => { setData(r); setError(null); }).catch((e) => { setData(null); setError(errorText(e)); });
  }, [state]);
  useEffect(() => { load(); }, [load]);
  const done = (text: string) => { setMessage(text); setMode(null); setOpen(null); setPicked(new Set()); load(); };
  const runSync = async () => {
    setSyncing(true); setError(null); setMessage(null);
    try { setSync(await pricingDesk.sync()); load(); } catch (e) { setError(errorText(e)); } finally { setSyncing(false); }
  };
  const settle = async (sku: string, item: string, keep: 'lion_bi' | 'quickbooks') => {
    try { await pricingDesk.settle(sku, item, keep); await runSync(); } catch (e) { setError(errorText(e)); }
  };

  const words = filter.trim().toLowerCase();
  const rows = (data?.products ?? []).filter((p) => !words || `${p.name} ${p.sku} ${p.brand} ${p.supplier_ref}`.toLowerCase().includes(words));
  const canEdit = data?.can_edit ?? false;
  return (
    <Panel title="Products" actions={canEdit && (
      <>
        <button type="button" className={btn} onClick={() => setMode(mode === 'add' ? null : 'add')}>Add a product</button>
        <button type="button" className={btnLight} onClick={() => setMode(mode === 'import' ? null : 'import')}>Bring in many</button>
        <button type="button" className={btnLight} disabled={syncing} onClick={runSync}>{syncing ? 'Syncing…' : 'Sync with QuickBooks'}</button>
      </>
    )}>
      <div className="space-y-3">
        <Notice error={error} message={message} />
        {mode === 'add' && <ProductForm countries={countries} onDone={done} onCancel={() => setMode(null)} />}
        {mode === 'import' && <ImportPanel onDone={done} onCancel={() => setMode(null)} />}
        {sync && (
          <div className="space-y-2 rounded-xl border border-slate-200 bg-slate-50 p-3 text-sm text-slate-800">
            <p>{sync.from_quickbooks} came from QuickBooks, {sync.sent} sent to QuickBooks, {sync.unchanged} already the same.</p>
            {sync.waiting > 0 && <p className="text-amber-400">{sync.waiting} changes are waiting to be sent. {sync.sending_off_reason}.</p>}
            {sync.failed.map((f) => <p key={f.sku} className="text-red-400">{f.sku}: {f.why}.</p>)}
            {sync.conflict_rows.map((c) => (
              <div key={c.sku} className="rounded-lg border border-amber-500/50 bg-white p-2">
                <p className="font-medium">{c.sku}: {c.why}</p>
                {c.theirs && c.item_id && (
                  <div className="mt-1 flex flex-wrap items-center gap-2 text-xs">
                    <button type="button" className={btnLight} onClick={() => settle(c.sku, c.item_id!, 'lion_bi')}>Keep Lion BI: {c.ours.name}, {usd(c.ours.price)}</button>
                    <button type="button" className={btnLight} onClick={() => settle(c.sku, c.item_id!, 'quickbooks')}>Keep QuickBooks: {c.theirs.name}, {usd(c.theirs.price)}</button>
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
        {data && data.rates_needed.length > 0 && data.sees_costs && (
          <div className="flex flex-wrap items-center gap-2 rounded-lg border border-amber-500/50 bg-slate-50 p-3 text-sm text-slate-800">
            <span>{data.rates_needed.length} tax, duty or tariff rates need confirming before these costs are final.</span>
            <button type="button" className={btnLight} onClick={onRates}>Confirm rates</button>
          </div>
        )}
        <div className="flex flex-wrap items-end gap-2">
          <Field label="Find"><input className={input} value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Name, code, brand or supplier" /></Field>
          <Field label="Price for state"><input className={`${input} w-20 uppercase`} maxLength={2} defaultValue={state} onChange={(e) => { const v = e.target.value.toUpperCase(); if (/^[A-Z]{2}$/.test(v)) setState(v); }} /></Field>
        </div>
        {canEdit && picked.size > 0 && <BulkEdit skus={[...picked]} countries={countries} onDone={done} />}
        {!data && !error && <p role="status" className="text-sm text-slate-500">Loading products…</p>}
        {data && data.products.length === 0 && <p className="text-sm text-slate-600">No products yet. Bring them in from QuickBooks or Excel, or add one.</p>}
        {rows.length > 0 && (
          <Grid head={[canEdit ? ' ' : '', 'Product', ...(data?.sees_costs ? ['FOB', 'Full cost'] : []), 'Price', ...(data?.sees_costs ? ['Margin'] : []), 'QuickBooks', '']}>
            {rows.map((p) => (
              <Fragment key={p.sku}>
                <tr className={row}>
                  <td className={cell}>{canEdit && <input type="checkbox" aria-label={`Select ${p.name}`} checked={picked.has(p.sku)} onChange={() => setPicked((s) => { const n = new Set(s); if (!n.delete(p.sku)) n.add(p.sku); return n; })} />}</td>
                  <td className={cell}><div className="font-medium">{p.name}</div><div className="text-xs text-slate-500">{p.sku}{p.tax_class ? ` · ${TAX_CLASSES[p.tax_class]}` : ''}{p.origin_country ? ` · ${p.origin_country}` : ''}</div></td>
                  {data?.sees_costs && <td className={cell}>{usd(p.fob_per_case)}</td>}
                  {data?.sees_costs && <td className={cell}>{p.cost?.total_per_case ? usd(p.cost.total_per_case) : <span className="text-amber-400">{p.missing.length ? 'Needs details' : 'Needs rates'}</span>}</td>}
                  <td className={cell}>{usd(p.price)}{p.price && <div className="text-xs text-slate-500">{p.price_approved ? 'Approved' : 'Not approved yet'}</div>}</td>
                  {data?.sees_costs && <td className={cell}>{p.margin_pct ? `${p.margin_pct}%` : '—'}</td>}
                  <td className={cell}><span title={p.qb_sync_note || undefined}><Tag tone={SYNC[p.qb_sync_state].tone}>{SYNC[p.qb_sync_state].text}</Tag></span></td>
                  <td className={`${cell} whitespace-nowrap text-right`}>
                    {data?.sees_costs && <button type="button" className="mr-3 text-xs underline" onClick={() => setOpen(open?.sku === p.sku && open.view === 'cost' ? null : { sku: p.sku, view: 'cost' })}>Cost</button>}
                    {canEdit && <button type="button" className="mr-3 text-xs underline" onClick={() => setOpen({ sku: p.sku, view: 'edit' })}>Change</button>}
                    {canEdit && <button type="button" className="text-xs underline" onClick={() => setOpen({ sku: p.sku, view: 'price' })}>New price</button>}
                  </td>
                </tr>
                {open?.sku === p.sku && (
                  <tr><td colSpan={9} className="bg-slate-50 p-3">
                    {open.view === 'cost' && <CostBreakdown product={p} />}
                    {open.view === 'price' && <ProposePrice product={p} state={state} onDone={done} />}
                    {open.view === 'edit' && (
                      <>
                        <ProductForm product={p} countries={countries} onDone={done} onCancel={() => setOpen(null)} />
                        <button type="button" className="mt-2 text-xs text-red-400 underline" onClick={() => pricingDesk.archive(p.sku).then(() => done(`${p.name} is hidden. Its history is kept.`)).catch((e) => setError(errorText(e)))}>Hide this product</button>
                      </>
                    )}
                  </td></tr>
                )}
              </Fragment>
            ))}
          </Grid>
        )}
      </div>
    </Panel>
  );
}
