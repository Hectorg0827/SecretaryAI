import { useCallback, useEffect, useState } from 'react';
import { errorText, pricingDesk, showRate, type Rate, type RateNeeded } from '../../lib/pricingDesk';
import { btn, cell, Grid, Notice, Panel, row, Tag } from './ui';

/** Official tax, duty and tariff rates. A person confirms each one before it is used in a price. */
export function RatesTab() {
  const [rates, setRates] = useState<Rate[] | null>(null);
  const [needed, setNeeded] = useState<RateNeeded[]>([]);
  const [readOn, setReadOn] = useState('');
  const [canConfirm, setCanConfirm] = useState(false);
  const [all, setAll] = useState(false);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [checked, setChecked] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const load = useCallback(() => {
    Promise.all([pricingDesk.rates(), pricingDesk.products('NY')]).then(([r, p]) => {
      setRates(r.rates); setReadOn(r.read_on); setCanConfirm(r.can_confirm); setNeeded(p.rates_needed);
    }).catch((e) => setError(errorText(e)));
  }, []);
  useEffect(() => { load(); }, [load]);

  const inUse = (r: Rate) => needed.some((n) => n.rule_key === r.rule_key && n.jurisdiction === r.jurisdiction && [r.category, 'all'].includes(r.category === 'all' ? 'all' : n.category));
  const shown = (rates ?? []).filter((r) => all || inUse(r) || r.state !== 'needs_confirmation');
  const confirm = async () => {
    setError(null);
    try {
      const { confirmed } = await pricingDesk.confirmRates([...picked]);
      setMessage(`${confirmed} rates confirmed. They are now used in your costs.`); setPicked(new Set()); setChecked(false); load();
    } catch (e) { setError(errorText(e)); }
  };
  const open = shown.filter((r) => r.state !== 'confirmed');
  return (
    <Panel title="Tax, duty and tariff rates">
      <div className="space-y-3">
        <Notice error={error} message={message} />
        <p className="text-sm text-slate-700">
          These rates were looked up{readOn ? ` on ${readOn}` : ''}. Open each official link, check the number, then confirm it. After that Lion BI uses it in every price and checks the page every month.
        </p>
        <label className="flex items-center gap-2 text-sm text-slate-700"><input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} /> Show every rate, not only the ones my products need</label>
        {!rates && !error && <p role="status" className="text-sm text-slate-500">Loading rates…</p>}
        {rates && shown.length === 0 && <p className="text-sm text-slate-600">Add your products first. The rates they need will be listed here.</p>}
        {shown.length > 0 && (
          <Grid head={[canConfirm ? ' ' : '', 'Rate', 'Value', 'Official source', 'Status']}>
            {shown.map((r) => (
              <tr key={r.key} className={row}>
                <td className={cell}>{canConfirm && r.state !== 'confirmed' && <input type="checkbox" aria-label={`Confirm ${r.title}`} checked={picked.has(r.key)} onChange={() => setPicked((s) => { const n = new Set(s); if (!n.delete(r.key)) n.add(r.key); return n; })} />}</td>
                <td className={cell}><div className="font-medium">{r.title}</div>{r.note && <div className="text-xs text-slate-500">{r.note}</div>}</td>
                <td className={cell}>{showRate(r.confirmed_value ?? r.suggested_value, r.unit)}</td>
                <td className={cell}><a className="underline" href={r.source_url} target="_blank" rel="noreferrer">Open</a></td>
                <td className={cell}><Tag tone={r.state === 'confirmed' ? 'green' : 'amber'}>{r.state === 'confirmed' ? 'Confirmed' : r.state === 'recheck' ? 'Check again' : 'Not confirmed'}</Tag>{r.last_checked && <div className="text-xs text-slate-500">{r.last_checked}</div>}</td>
              </tr>
            ))}
          </Grid>
        )}
        {canConfirm && open.length > 0 && (
          <div className="flex flex-wrap items-center gap-3 rounded-lg border border-slate-200 bg-slate-50 p-3 text-sm text-slate-800">
            <button type="button" className="text-xs underline" onClick={() => setPicked(new Set(open.map((r) => r.key)))}>Select all shown</button>
            <label className="flex items-center gap-2"><input type="checkbox" checked={checked} onChange={(e) => setChecked(e.target.checked)} /> I checked the selected rates against their official links</label>
            <button type="button" className={btn} disabled={!checked || picked.size === 0} onClick={confirm}>Confirm {picked.size || ''} rates</button>
          </div>
        )}
        {!canConfirm && rates && <p className="text-xs text-slate-600">An owner or manager confirms rates.</p>}
      </div>
    </Panel>
  );
}
