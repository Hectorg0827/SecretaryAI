import { useState, type FormEvent } from 'react';
import { SupplierPicker } from '../../components/ui/Picker';
import { billBacks, errorText, PROOF, type Arrangement, type Basis, type Method, type Proof, type Supplier } from '../../lib/billBacks';
import { btn, btnLight, Field, input, Notice } from '../pricing/ui';

const RATE: Record<Basis, string> = { promotion_share: 'Percent of the promotion it pays', per_case: 'Dollars per case', percent_of_sales: 'Percent of net sales' };

/** One supplier's arrangement, or the same details for several. Only what was changed is sent. */
export function ArrangementForm({ names, supplier, isNew, onDone, onCancel }: {
  names: string[]; supplier?: Supplier; isNew?: boolean; onDone: (message: string) => void; onCancel: () => void;
}) {
  const [name, setName] = useState('');
  const [set, setSet] = useState<Arrangement>({});
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const now = <K extends keyof Arrangement>(k: K) => (k in set ? set[k] : supplier?.[k]);
  const text = (k: 'pays_rate' | 'contact_name' | 'contact_email' | 'notes') => ({ className: `${input} w-full`, value: (now(k) as string | null) ?? '', onChange: (e: { target: { value: string } }) => setSet({ ...set, [k]: e.target.value || null }) });
  const days = (k: 'claim_deadline_days' | 'usual_pay_days', max: number) => ({ className: `${input} w-full`, type: 'number', min: 1, max, value: (now(k) as number | null) ?? '', onChange: (e: { target: { value: string } }) => setSet({ ...set, [k]: e.target.value ? Number(e.target.value) : null }) });
  const proof = (now('proof_required') as Proof[] | null) ?? [];
  const basis = now('pays_basis') as Basis | null | undefined;
  const save = async (event: FormEvent) => {
    event.preventDefault(); setSaving(true); setError(null);
    try {
      const { saved } = await billBacks.saveSuppliers(isNew ? [name] : names, set);
      onDone(saved === 1 ? `${isNew ? name : names[0]}: saved.` : `${saved} suppliers saved.`);
    } catch (e) { setError(errorText(e)); setSaving(false); }
  };
  return (
    <form onSubmit={save} className="space-y-3 rounded-xl border border-slate-200 bg-slate-50 p-4">
      <h3 className="text-sm font-semibold text-slate-900">{isNew ? 'Add a supplier' : names.length > 1 ? `Same details for ${names.length} suppliers` : names[0]}</h3>
      <Notice error={error} />
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {isNew && <Field label="Supplier"><SupplierPicker required className="w-full" value={name} onPick={(c) => setName(c?.id ?? '')} /></Field>}
        <Field label="Pays bill backs by"><select className={`${input} w-full`} value={(now('settlement_method') as string) ?? ''} onChange={(e) => setSet({ ...set, settlement_method: (e.target.value || null) as Method | null })}>
          <option value="">I don’t know yet</option><option value="credit">Credit on our account</option><option value="check">Check</option></select></Field>
        <Field label="What it pays"><select className={`${input} w-full`} value={basis ?? ''} onChange={(e) => setSet({ ...set, pays_basis: (e.target.value || null) as Basis | null, pays_rate: null })}>
          <option value="">I don’t know yet</option><option value="promotion_share">A share of each promotion</option><option value="per_case">An amount per case</option><option value="percent_of_sales">A percent of sales</option></select></Field>
        {basis && <Field label={RATE[basis]}><input inputMode="decimal" pattern="[0-9]{1,5}(\.[0-9]{1,4})?" title="Numbers only, for example 2.50" {...text('pays_rate')} /></Field>}
        <Field label="Days to claim after a promotion ends"><input {...days('claim_deadline_days', 730)} /></Field>
        <Field label="Days it usually takes to pay"><input {...days('usual_pay_days', 365)} /></Field>
        <Field label="Contact"><input maxLength={120} {...text('contact_name')} /></Field>
        <Field label="Contact email"><input type="email" maxLength={254} {...text('contact_email')} /></Field>
      </div>
      <fieldset className="flex flex-wrap gap-4 text-sm text-slate-700"><legend className="mb-1 text-xs font-medium text-slate-600">Proof it asks for</legend>
        {(Object.keys(PROOF) as Proof[]).map((p) => <label key={p} className="flex items-center gap-2"><input type="checkbox" checked={proof.includes(p)} onChange={() => setSet({ ...set, proof_required: proof.includes(p) ? proof.filter((x) => x !== p) : [...proof, p] })} />{PROOF[p]}</label>)}
      </fieldset>
      <label className="flex items-center gap-2 text-sm text-slate-700"><input type="checkbox" checked={Boolean(now('no_bill_backs'))} onChange={(e) => setSet({ ...set, no_bill_backs: e.target.checked })} /> This supplier does not pay bill backs</label>
      <Field label="Notes"><input maxLength={1000} {...text('notes')} /></Field>
      <div className="flex gap-2"><button type="submit" className={btn} disabled={saving || Object.keys(set).length === 0}>Save</button><button type="button" className={btnLight} onClick={onCancel}>Cancel</button></div>
    </form>
  );
}
