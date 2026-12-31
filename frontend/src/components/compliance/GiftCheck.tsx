import { useState } from 'react';
import { complianceDepartmentApi as dept, type TradeCheck } from '../../lib/complianceDepartmentApi';
import { tl } from '../../lib/i18n';
import { errorText, INPUT, PLACES, PRIMARY } from './shared';

export function GiftCheck() {
  const [kind, setKind] = useState('gift');
  const [value, setValue] = useState('');
  const [place, setPlace] = useState('US-NY');
  const [category, setCategory] = useState('all');
  const [result, setResult] = useState<TradeCheck | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const check = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    setResult(null);
    try {
      // Federal rules always apply together with the state's.
      setResult(await dept.tradeCheck({ kind, value_usd: value.trim(), jurisdictions: ['US', place], product_category: category }));
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  };
  const answer: Record<string, [string, string]> = {
    within_verified_limits: [tl('Within the confirmed limit', 'Dentro del límite confirmado'), 'text-green-800'],
    needs_person_review: [tl('Read the rule before you decide', 'Lea la regla antes de decidir'), 'text-amber-800'],
    blocked_by_verified_rule: [tl('Not allowed by a confirmed rule', 'No permitido por una regla confirmada'), 'text-red-700'],
  };
  return (
    <div className="space-y-4">
      <div>
        <h3 className="font-semibold text-slate-900">{tl('Check a gift, discount or promotion', 'Revisar un regalo, descuento o promoción')}</h3>
        <p className="mt-1 text-sm text-slate-600">{tl('Before you offer something to a store, see what the state and federal rules say.', 'Antes de ofrecer algo a una tienda, vea qué dicen las reglas del estado y las federales.')}</p>
      </div>
      <form onSubmit={(e) => void check(e)} className="grid items-end gap-3 sm:grid-cols-5">
        <label className="text-xs font-medium text-slate-700">{tl('What', 'Qué')}
          <select className={INPUT} value={kind} onChange={(e) => setKind(e.target.value)}>
            <option value="gift">{tl('Gift or free item', 'Regalo o artículo gratis')}</option><option value="discount">{tl('Discount', 'Descuento')}</option><option value="promotion">{tl('Promotion', 'Promoción')}</option></select></label>
        <label className="text-xs font-medium text-slate-700">{tl('Value in $', 'Valor en $')}
          <input required inputMode="decimal" pattern="\d{1,8}(\.\d{1,2})?" className={INPUT} value={value} onChange={(e) => setValue(e.target.value)} /></label>
        <label className="text-xs font-medium text-slate-700">{tl('State', 'Estado')}
          <select className={INPUT} value={place} onChange={(e) => setPlace(e.target.value)}>
            {Object.entries(PLACES).filter(([k]) => k !== 'US').map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
        <label className="text-xs font-medium text-slate-700">{tl('Product', 'Producto')}
          <select className={INPUT} value={category} onChange={(e) => setCategory(e.target.value)}>
            <option value="all">{tl('Any', 'Cualquiera')}</option><option value="wine">{tl('Wine', 'Vino')}</option><option value="spirits">{tl('Spirits', 'Licores')}</option><option value="beer">{tl('Beer', 'Cerveza')}</option></select></label>
        <button type="submit" className={PRIMARY} disabled={busy}>{tl('Check', 'Revisar')}</button>
      </form>
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
      {result && (
        <div className="space-y-3 text-sm">
          <p className={`font-semibold ${answer[result.overall][1]}`}>{answer[result.overall][0]}</p>
          {result.findings.map((f) => (
            <div key={f.jurisdiction_code} className="border-t border-slate-200 pt-2">
              <p className="font-medium text-slate-900">{PLACES[f.jurisdiction_code]}</p>
              <p className="text-slate-700">{f.explanation}</p>
              {f.source_url && <a className="underline" href={f.source_url} target="_blank" rel="noreferrer noopener">{tl('Official page', 'Página oficial')}</a>}
            </div>
          ))}
          <p className="text-xs text-slate-500">{tl('This is not legal advice.', 'Esto no es asesoría legal.')}</p>
        </div>
      )}
    </div>
  );
}
