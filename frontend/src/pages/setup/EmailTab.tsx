import { useCallback, useEffect, useState } from 'react';
import { companySetup, errorText, SENDER_CATEGORIES, type SenderCategory, type SenderRule } from '../../lib/companySetup';
import { btn, cell, Field, Grid, input, Notice, Panel, row } from '../pricing/ui';

export function EmailTab() {
  const [rules, setRules] = useState<SenderRule[] | null>(null);
  const [who, setWho] = useState('');
  const [category, setCategory] = useState<SenderCategory>('supplier_update');
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => { companySetup.senderRules().then((r) => { setRules(r.rules); setError(null); }).catch((e) => setError(errorText(e))); }, []);
  useEffect(() => { load(); }, [load]);
  const value = who.trim().toLowerCase().replace(/^@/, '');
  const isAddress = value.includes('@');
  return (
    <Panel title="Where should emails go?">
      <div className="space-y-3">
        <Notice error={error} />
        <p className="text-sm text-slate-700">Tell Lola once, and new emails from that sender always go to the right group.</p>
        <form className="flex flex-wrap items-end gap-2" onSubmit={(e) => { e.preventDefault(); companySetup.addSenderRule(isAddress ? 'address' : 'domain', value, category).then(() => { setWho(''); load(); }).catch((x) => setError(errorText(x))); }}>
          <Field label="Email address, or company site" hint="ana@bodega.com, or bodega.com for everyone there"><input required minLength={3} maxLength={320} className={`${input} w-72`} value={who} onChange={(e) => setWho(e.target.value)} /></Field>
          <Field label="Goes to"><select className={input} value={category} onChange={(e) => setCategory(e.target.value as SenderCategory)}>{(Object.keys(SENDER_CATEGORIES) as SenderCategory[]).map((c) => <option key={c} value={c}>{SENDER_CATEGORIES[c]}</option>)}</select></Field>
          <button type="submit" className={btn}>Save rule</button>
        </form>
        {rules?.length === 0 && <p className="text-sm text-slate-600">No rules yet.</p>}
        {rules && rules.length > 0 && <Grid head={['From', 'Goes to', '']}>{rules.map((r) => <tr key={r.id} className={row}><td className={cell}>{r.match_type === 'domain' ? `Everyone at ${r.match_value}` : r.match_value}</td><td className={cell}>{SENDER_CATEGORIES[r.category]}</td><td className={cell}><button type="button" className="text-xs underline" onClick={() => companySetup.deleteSenderRule(r.id).then(load).catch((x) => setError(errorText(x)))}>Remove</button></td></tr>)}</Grid>}
      </div>
    </Panel>
  );
}
