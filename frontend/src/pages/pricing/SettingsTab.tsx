import { useState } from 'react';
import { errorText, pricingDesk, type DeskSettings, type SettingsResponse } from '../../lib/pricingDesk';
import { btn, Field, input, Notice, Panel } from './ui';

export function SettingsTab({ data, onSaved }: { data: SettingsResponse; onSaved: () => void }) {
  const [s, setS] = useState<DeskSettings>(data.settings);
  const [states, setStates] = useState(data.settings.posting_states.join(', '));
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const text = (k: 'default_freight_per_case' | 'default_other_per_case' | 'default_shipment_cases' | 'target_margin_pct') => ({
    className: `${input} w-full`, inputMode: 'decimal' as const, disabled: !data.can_edit, value: s[k] ?? '',
    onChange: (e: { target: { value: string } }) => setS({ ...s, [k]: e.target.value }),
  });
  const save = () => {
    setError(null); setMessage(null);
    const posting = states.split(/[\s,]+/).map((x) => x.toUpperCase()).filter(Boolean);
    pricingDesk.saveSettings({
      default_freight_per_case: s.default_freight_per_case || null, default_other_per_case: s.default_other_per_case || null, default_shipment_cases: s.default_shipment_cases || null,
      target_margin_pct: s.target_margin_pct || null, posting_states: posting, ny_posting_type: s.ny_posting_type, quickbooks_sync: s.quickbooks_sync,
    }).then(() => { setMessage('Saved.'); onSaved(); }).catch((e) => setError(errorText(e)));
  };
  return (
    <Panel title="Pricing settings">
      <div className="space-y-4">
        <Notice error={error} message={message} />
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <Field label="Usual freight per case ($)" hint="Used when a product has none"><input {...text('default_freight_per_case')} /></Field>
          <Field label="Broker and other costs per case ($)"><input {...text('default_other_per_case')} /></Field>
          <Field label="Usual cases per shipment" hint="Spreads the customs fee"><input {...text('default_shipment_cases')} /></Field>
          <Field label="Target margin %"><input {...text('target_margin_pct')} /></Field>
          <Field label="States where you post prices" hint="Two letters, separated by commas"><input className={`${input} w-full uppercase`} disabled={!data.can_edit} value={states} onChange={(e) => setStates(e.target.value)} /></Field>
          <Field label="Your New York posting is for" hint="Retail is due the 5th; wholesale the 25th"><select className={`${input} w-full`} disabled={!data.can_edit} value={s.ny_posting_type} onChange={(e) => setS({ ...s, ny_posting_type: e.target.value as DeskSettings['ny_posting_type'] })}><option value="retail">Sales to retailers</option><option value="wholesale">Sales to wholesalers</option></select></Field>
        </div>
        <label className="flex items-start gap-2 text-sm text-slate-800">
          <input type="checkbox" className="mt-1" disabled={!data.can_edit} checked={s.quickbooks_sync} onChange={(e) => setS({ ...s, quickbooks_sync: e.target.checked })} />
          <span>Send new products, name changes and approved prices to QuickBooks.
            {!data.quickbooks_writing_available && <span className="block text-xs text-amber-400">{data.quickbooks_writing_note}. Changes will wait until it is on.</span>}</span>
        </label>
        {data.can_edit ? <button type="button" className={btn} onClick={save}>Save settings</button> : <p className="text-xs text-slate-600">An owner or manager can change these.</p>}
      </div>
    </Panel>
  );
}
