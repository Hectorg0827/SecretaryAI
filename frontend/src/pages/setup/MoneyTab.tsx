import { useEffect, useState } from 'react';
import { companySetup, errorText, type CostPool, type Driver, type MoneySettings } from '../../lib/companySetup';
import { btn, btnLight, Field, input, Notice, Panel } from '../pricing/ui';

const SPLIT: Record<Driver, string> = { revenue: 'By each brand’s sales', cases: 'By cases sold', orders: 'By number of invoices', equal: 'Equally', manual: 'By percentages already saved' };

export function MoneyTab() {
  const [m, setM] = useState<MoneySettings | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  useEffect(() => { companySetup.money().then(setM).catch((e) => setError(errorText(e))); }, []);
  if (!m) return error ? <Notice error={error} /> : <p role="status" className="text-sm text-slate-500">Loading…</p>;
  const pools = m.allocation_model?.cost_pools ?? [];
  const setPool = (i: number, change: Partial<CostPool>) => setM({ ...m, allocation_model: { cost_pools: pools.map((p, j) => (j === i ? { ...p, ...change } : p)) } });
  const add = () => setM({ ...m, allocation_model: { cost_pools: [...pools, { key: `cost_${Date.now().toString(36)}`, label: '', amount: '', driver: 'revenue' }] } });
  const save = () => {
    setError(null); setMessage(null);
    companySetup.saveMoney({ currency: m.currency || null, low_cash_threshold: m.low_cash_threshold || null, allocation_model: { cost_pools: pools } }).then((r) => { setM(r); setMessage('Saved.'); }).catch((e) => setError(errorText(e)));
  };
  return (
    <div className="space-y-4">
      <Notice error={error} message={message} />
      <Panel title="Cash">
        <div className="flex flex-wrap gap-3">
          <Field label="QuickBooks currency" hint="Three letters, for example USD"><input maxLength={3} className={`${input} w-24 uppercase`} value={m.currency ?? ''} onChange={(e) => setM({ ...m, currency: e.target.value.toUpperCase().replace(/[^A-Z]/g, '') })} /></Field>
          <Field label="Warn me when cash falls below ($)"><input inputMode="decimal" className={input} value={m.low_cash_threshold ?? ''} onChange={(e) => setM({ ...m, low_cash_threshold: e.target.value })} /></Field>
        </div>
      </Panel>
      <Panel title="Shared costs" actions={<button type="button" className={btnLight} onClick={add}>Add a cost</button>}>
        <p className="mb-3 text-sm text-slate-700">Costs like rent or delivery that belong to all brands. Lion BI shares them out so each brand’s profit is real.</p>
        <div className="space-y-2">{pools.map((p, i) => (
          <div key={p.key} className="flex flex-wrap items-end gap-2">
            <Field label="Cost"><input maxLength={80} className={input} placeholder="Warehouse rent" value={p.label} onChange={(e) => setPool(i, { label: e.target.value })} /></Field>
            <Field label="Amount ($)"><input inputMode="decimal" className={`${input} w-32`} value={p.amount} onChange={(e) => setPool(i, { amount: e.target.value })} /></Field>
            <Field label="Share it"><select className={input} value={p.driver} onChange={(e) => setPool(i, { driver: e.target.value as Driver })}>{(Object.keys(SPLIT) as Driver[]).filter((k) => k !== 'manual' || p.manual_shares).map((k) => <option key={k} value={k}>{SPLIT[k]}</option>)}</select></Field>
            <button type="button" className="pb-2 text-xs underline text-slate-700" onClick={() => setM({ ...m, allocation_model: { cost_pools: pools.filter((_, j) => j !== i) } })}>Remove</button>
          </div>))}</div>
      </Panel>
      <button type="button" className={btn} disabled={!m.settings_available || pools.some((p) => !p.label.trim() || !/^\d+(\.\d{1,2})?$/.test(p.amount))} onClick={save}>Save money settings</button>
      {!m.settings_available && <p className="text-xs text-amber-400">These settings cannot be saved right now.</p>}
    </div>
  );
}
