import { useCallback, useEffect, useState, type FormEvent } from 'react';
import { companySetup, errorText, today, type CaseSize, type SpecialPrice, type StateRates } from '../../lib/companySetup';
import { btn, btnLight, cell, Field, Grid, input, Notice, Panel, row } from '../pricing/ui';

const NEW_STATE: StateRates = { state_code: '', importer_margin_pct: null, state_excise_per_case: null, wholesaler_markup_pct: null, retailer_markup_pct: null, sales_tax_pct: null, source_note: '' };
const RATES = [['importer_margin_pct', 'Your margin %'], ['state_excise_per_case', 'State tax per case ($)'], ['wholesaler_markup_pct', 'Wholesaler markup %'], ['retailer_markup_pct', 'Store markup %'], ['sales_tax_pct', 'Sales tax %']] as const;
const NEW_SIZE: CaseSize = { sku: '', bottles_per_case: null, bottle_size_ml: null, annual_volume_cases: null };
/** The database may answer with a number; the server only accepts text. */
const text = (value: string | number | null) => (value === null || value === '' ? null : String(value));
const NEW_SPECIAL = () => ({ customer_ref: '', customer_name: '', sku: '', special_price_per_case: '', starts_on: today(), ends_on: '', reason: '' });

export function PricesTab() {
  const [states, setStates] = useState<StateRates[] | null>(null);
  const [sizes, setSizes] = useState<CaseSize[]>([]);
  const [specials, setSpecials] = useState<SpecialPrice[] | null>(null);
  const [customers, setCustomers] = useState<{ id: string; name: string }[]>([]);
  const [s, setS] = useState<StateRates | null>(null);
  const [isNew, setIsNew] = useState(false);
  const [z, setZ] = useState<CaseSize>(NEW_SIZE);
  const [d, setD] = useState(NEW_SPECIAL);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const load = useCallback(() => {
    companySetup.rates().then((r) => { setStates(r.states); setSizes(r.sku_profiles); }).catch((e) => setError(errorText(e)));
    companySetup.specials().then((r) => setSpecials(r.items)).catch((e) => setError(errorText(e)));
  }, []);
  useEffect(() => { load(); companySetup.customers().then((r) => setCustomers(r.customers)).catch(() => setCustomers([])); }, [load]);
  const run = (call: Promise<unknown>, m: string, after: () => void) => { setError(null); call.then(() => { setMessage(m); after(); load(); }).catch((e) => { setError(errorText(e)); setMessage(null); }); };
  const saveState = (e: FormEvent) => { e.preventDefault(); if (!s) return; if (isNew && states?.some((x) => x.state_code === s.state_code)) { setError(`${s.state_code} is already in the list. Press Change next to it.`); return; } run(companySetup.saveState(Object.fromEntries([...RATES.map(([k]) => [k, text(s[k])]), ['state_code', s.state_code], ['source_note', s.source_note ?? '']]) as unknown as StateRates), `${s.state_code} saved.`, () => setS(null)); };
  return (
    <div className="space-y-4">
      <Notice error={error} message={message} />
      <Panel title="Special prices for a customer">
        <div className="space-y-3">
          <p className="text-sm text-slate-700">Record each deal so Lola does not flag it as a wrong price. This does not change QuickBooks.</p>
          <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); run(companySetup.addSpecial({ ...d, ends_on: d.ends_on || null }), 'Special price saved.', () => setD(NEW_SPECIAL())); }}>
            <Field label="Customer"><select required className={input} value={d.customer_ref} onChange={(e) => setD({ ...d, customer_ref: e.target.value, customer_name: customers.find((c) => c.id === e.target.value)?.name ?? '' })}><option value="">Choose</option>{customers.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}</select></Field>
            <Field label="Product code (SKU)"><input required maxLength={120} className={input} value={d.sku} onChange={(e) => setD({ ...d, sku: e.target.value })} /></Field>
            <Field label="Price per case ($)"><input required inputMode="decimal" pattern="[0-9]{1,12}(\.[0-9]{1,6})?" className={`${input} w-28`} value={d.special_price_per_case} onChange={(e) => setD({ ...d, special_price_per_case: e.target.value })} /></Field>
            <Field label="Starts"><input required type="date" className={input} value={d.starts_on} onChange={(e) => setD({ ...d, starts_on: e.target.value })} /></Field>
            <Field label="Ends (optional)"><input type="date" className={input} min={d.starts_on} value={d.ends_on} onChange={(e) => setD({ ...d, ends_on: e.target.value })} /></Field>
            <Field label="Why"><input maxLength={500} className={input} value={d.reason} onChange={(e) => setD({ ...d, reason: e.target.value })} /></Field>
            <button type="submit" className={btn}>Save price</button>
          </form>
          {specials && specials.filter((x) => x.status === 'active').length > 0 && <Grid head={['Customer', 'Product', 'Price', 'Dates', '']}>{specials.filter((x) => x.status === 'active').map((x) => (
            <tr key={x.id} className={row}><td className={cell}>{x.customer_name || x.customer_ref}</td><td className={cell}>{x.sku}</td><td className={cell}>${x.special_price_per_case}</td><td className={cell}>{x.starts_on} to {x.ends_on ?? 'no end'}</td>
              <td className={cell}><button type="button" className="text-xs underline" onClick={() => run(companySetup.endSpecial(x.id), 'Special price ended.', () => undefined)}>End it today</button></td></tr>))}</Grid>}
        </div>
      </Panel>
      <Panel title="Markups and taxes by state" actions={<button type="button" className={btnLight} onClick={() => { setS(NEW_STATE); setIsNew(true); }}>Add a state</button>}>
        <p className="mb-3 text-sm text-slate-700">Used by the landed cost and shelf price report. Write where each number comes from.</p>
        {s && (
          <form className="mb-3 flex flex-wrap items-end gap-2 rounded-xl border border-slate-200 bg-slate-50 p-3" onSubmit={saveState}>
            <Field label="State"><input required maxLength={2} pattern="[A-Z]{2}" disabled={!isNew} className={`${input} w-16`} value={s.state_code} onChange={(e) => setS({ ...s, state_code: e.target.value.toUpperCase() })} /></Field>
            {RATES.map(([k, label]) => <Field key={k} label={label}><input inputMode="decimal" pattern="[0-9]{1,12}(\.[0-9]{1,4})?" className={`${input} w-28`} value={s[k] ?? ''} onChange={(e) => setS({ ...s, [k]: e.target.value })} /></Field>)}
            <Field label="Where the numbers come from"><input maxLength={300} className={input} value={s.source_note ?? ''} onChange={(e) => setS({ ...s, source_note: e.target.value })} /></Field>
            <button type="submit" className={btn}>Save state</button><button type="button" className={btnLight} onClick={() => setS(null)}>Cancel</button>
          </form>
        )}
        {states && states.length > 0 && <Grid head={['State', ...RATES.map(([, l]) => l), '']}>{states.map((x) => <tr key={x.state_code} className={row}><td className={cell}>{x.state_code}</td>{RATES.map(([k]) => <td key={k} className={cell}>{x[k] ?? '—'}</td>)}<td className={cell}><button type="button" className="text-xs underline" onClick={() => { setS(x); setIsNew(false); }}>Change</button></td></tr>)}</Grid>}
      </Panel>
      <Panel title="Case sizes">
        <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); run(companySetup.saveCaseSize({ ...z, sku: z.sku.trim(), annual_volume_cases: text(z.annual_volume_cases) }), 'Case size saved.', () => setZ(NEW_SIZE)); }}>
          <Field label="Product code (SKU)"><input required maxLength={120} className={input} value={z.sku} onChange={(e) => setZ({ ...z, sku: e.target.value })} /></Field>
          <Field label="Bottles per case"><input type="number" min={1} max={1000} className={`${input} w-24`} value={z.bottles_per_case ?? ''} onChange={(e) => setZ({ ...z, bottles_per_case: e.target.value ? Number(e.target.value) : null })} /></Field>
          <Field label="Bottle size (ml)"><input type="number" min={1} max={100000} className={`${input} w-24`} value={z.bottle_size_ml ?? ''} onChange={(e) => setZ({ ...z, bottle_size_ml: e.target.value ? Number(e.target.value) : null })} /></Field>
          <Field label="Cases per year"><input inputMode="decimal" pattern="[0-9]{1,12}(\.[0-9]{1,3})?" className={`${input} w-24`} value={z.annual_volume_cases ?? ''} onChange={(e) => setZ({ ...z, annual_volume_cases: e.target.value })} /></Field>
          <button type="submit" className={btn}>Save case size</button>
        </form>
        {sizes.length > 0 && <Grid head={['Product', 'Bottles per case', 'Bottle ml', 'Cases per year', '']}>{sizes.map((x) => <tr key={x.sku} className={row}><td className={cell}>{x.sku}</td><td className={cell}>{x.bottles_per_case ?? '—'}</td><td className={cell}>{x.bottle_size_ml ?? '—'}</td><td className={cell}>{x.annual_volume_cases ?? '—'}</td><td className={cell}><button type="button" className="text-xs underline" onClick={() => setZ(x)}>Change</button></td></tr>)}</Grid>}
      </Panel>
    </div>
  );
}
