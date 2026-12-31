import { useCallback, useEffect, useState } from 'react';
import { errorText, pricingDesk, todayIso, usd, type PublishedCheck, type PublishedRow } from '../../lib/pricingDesk';
import { btn, btnLight, cell, Field, Grid, input, Notice, Panel, row, Tag } from './ui';

const RESULT: Record<PublishedRow['result'], { tone: 'green' | 'red' | 'amber'; text: string }> = {
  match: { tone: 'green', text: 'Matches' }, different: { tone: 'red', text: 'Wrong price' }, missing: { tone: 'red', text: 'Not listed' }, unclear: { tone: 'amber', text: 'Please check' },
};

/** Approved prices compared with QuickBooks, the SLA posting, SevenFifty and other publications. */
export function PublishedTab({ canCheck }: { canCheck: boolean }) {
  const [checks, setChecks] = useState<PublishedCheck[] | null>(null);
  const [sources, setSources] = useState<Record<string, string>>({});
  const [current, setCurrent] = useState<PublishedCheck | null>(null);
  const [f, setF] = useState({ source: 'sla_ny', market: 'NY', price_month: `${todayIso().slice(0, 7)}`, label: '' });
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => { pricingDesk.published().then((r) => { setChecks(r.checks); setSources(r.sources); }).catch((e) => setError(errorText(e))); }, []);
  useEffect(() => { load(); }, [load]);
  const run = async (call: () => Promise<PublishedCheck>) => {
    setBusy(true); setError(null);
    try { setCurrent(await call()); setText(''); load(); } catch (e) { setError(errorText(e)); } finally { setBusy(false); }
  };
  const fields = { ...f, price_month: `${f.price_month}-01` };
  const order = ['different', 'missing', 'unclear', 'match'];
  return (
    <div className="space-y-4">
      <Notice error={error} />
      {canCheck && (
        <Panel title="Check published prices" actions={<button type="button" className={btnLight} disabled={busy} onClick={() => run(pricingDesk.publishedQuickBooks)}>Check QuickBooks now</button>}>
          <p className="mb-3 text-sm text-slate-700">
            QuickBooks is checked every day by itself. For the others, upload or paste the price list you see there and Lola compares every product.{' '}
            <a className="underline" href="https://www.nyslapricepostings.com/public/price-lookup" target="_blank" rel="noreferrer">Open the SLA price lookup</a>
          </p>
          <div className="flex flex-wrap items-end gap-2">
            <Field label="Where is it published?"><select className={input} value={f.source} onChange={(e) => setF({ ...f, source: e.target.value })}>{Object.entries(sources).filter(([k]) => k !== 'quickbooks').map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></Field>
            {f.source === 'other' && <Field label="Name"><input className={input} value={f.label} maxLength={80} onChange={(e) => setF({ ...f, label: e.target.value })} /></Field>}
            <Field label="State"><input className={`${input} w-16 uppercase`} maxLength={2} value={f.market} onChange={(e) => setF({ ...f, market: e.target.value.toUpperCase() })} /></Field>
            <Field label="Price month"><input type="month" className={input} value={f.price_month} onChange={(e) => setF({ ...f, price_month: e.target.value })} /></Field>
            <Field label="Excel or CSV file"><input type="file" accept=".xlsx,.xlsm,.csv,.txt,.tsv" className="text-xs" disabled={busy} onChange={(e) => { const file = e.target.files?.[0]; e.target.value = ''; if (file) void run(() => pricingDesk.publishedFile(fields, file)); }} /></Field>
          </div>
          <div className="mt-3 space-y-2">
            <textarea aria-label="Pasted price list" rows={3} className={`${input} w-full`} placeholder="Or copy the price list, with its column titles, and paste it here" value={text} onChange={(e) => setText(e.target.value)} />
            <button type="button" className={btn} disabled={busy || !text.trim()} onClick={() => run(() => pricingDesk.publishedText(fields, text))}>{busy ? 'Comparing…' : 'Compare'}</button>
          </div>
        </Panel>
      )}
      {current && (
        <Panel title={`${current.source_label || sources[current.source] || current.source}, ${current.price_month.slice(0, 7)}`}>
          <p className="mb-2 text-sm text-slate-700">{current.summary.match} match, {current.summary.different} wrong, {current.summary.missing} not listed, {current.summary.unclear} to check by eye.</p>
          <Grid head={['Product', 'Approved', 'Published', '']}>
            {[...current.results].sort((a, b) => order.indexOf(a.result) - order.indexOf(b.result)).map((r) => (
              <tr key={`${r.sku}-${r.approved_price}`} className={row}><td className={cell}>{r.name}</td><td className={cell}>{usd(r.approved_price)}</td><td className={cell}>{usd(r.published_price)}</td>
                <td className={cell}><Tag tone={RESULT[r.result].tone}>{RESULT[r.result].text}</Tag>{r.why && <div className="text-xs text-slate-500">{r.why}</div>}</td></tr>
            ))}
          </Grid>
        </Panel>
      )}
      <Panel title="Earlier checks">
        {checks && checks.length === 0 && <p className="text-sm text-slate-600">No checks yet.</p>}
        <ul className="space-y-1 text-sm text-slate-700">{checks?.map((c) => (
          <li key={c.id}><button type="button" className="underline" onClick={() => setCurrent(c)}>{c.source_label || sources[c.source]} · {c.price_month.slice(0, 7)}</button> · {c.summary.match} match{c.summary.different + c.summary.missing > 0 && <span className="text-red-400">, {c.summary.different + c.summary.missing} to fix</span>} · {c.created_at?.slice(0, 10)}</li>
        ))}</ul>
      </Panel>
    </div>
  );
}
