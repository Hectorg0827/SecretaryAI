import { useEffect, useState } from 'react';
import { ArrowRight, RefreshCw } from 'lucide-react';
import { complianceDepartmentApi as api } from '../../lib/complianceDepartmentApi';

type Metric = { value: string; detail: string; unavailable?: boolean };
type Metrics = { catalog: Metric; rules: Metric; market: Metric };
const loading: Metric = { value: '—', detail: 'Loading evidence…' };
const unavailable: Metric = { value: '—', detail: 'Source unavailable · retry', unavailable: true };

export function ComplianceIntelligenceCards({ onCatalog, onRules, onMarket }: {
  onCatalog: () => void; onRules: () => void; onMarket: () => void;
}) {
  const [metrics, setMetrics] = useState<Metrics>({catalog: loading, rules: loading, market: loading});
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    let live = true;
    setMetrics({catalog: loading, rules: loading, market: loading});
    const update = (key: keyof Metrics, value: Metric) => { if (live) setMetrics(prev => ({...prev, [key]: value})); };
    Promise.resolve().then(() => api.marketCatalog()).then(r => {
      if (!Number.isInteger(r.count) || !Number.isInteger(r.matched) || r.matched < 0 || r.matched > r.count || !Array.isArray(r.products) || r.products.length !== r.count) throw new Error();
      update('catalog', { value: String(r.count - r.matched), detail: r.matched + ' / ' + r.count + ' catalog SKUs matched' });
    }).catch(() => update('catalog', unavailable));
    Promise.resolve().then(() => api.official()).then(r => {
      if (!Number.isInteger(r.count) || !Number.isInteger(r.confirmed) || r.confirmed < 0 || r.confirmed > r.count || !Array.isArray(r.rules) || r.rules.length !== r.count) throw new Error();
      update('rules', { value: String(r.count - r.confirmed), detail: r.confirmed + ' / ' + r.count + ' curated rules confirmed' });
    }).catch(() => update('rules', unavailable));
    Promise.resolve().then(() => api.marketApplications()).then(r => {
      if (!Array.isArray(r.applications)) throw new Error();
      const review = r.applications.filter(a => a.status === 'ready_for_review').length;
      const renewal = r.applications.filter(a => a.renewal && a.renewal.level !== 'recorded').length;
      update('market', { value: String(review + renewal), detail: review + ' awaiting sign-off · ' + renewal + ' renewal attention' });
    }).catch(() => update('market', unavailable));
    return () => { live = false; };
  }, [attempt]);
  const cards = [
    { key: 'catalog' as const, label: 'Product registry gaps', action: 'Review catalog', go: onCatalog },
    { key: 'rules' as const, label: 'Curated rules to confirm', action: 'Confirm rules', go: onRules },
    { key: 'market' as const, label: 'Market access attention', action: 'Manage applications', go: onMarket },
  ];
  return <section aria-label="Compliance intelligence" className="mb-6">
    <div className="mb-3 flex items-center justify-between"><h2 className="font-semibold text-slate-900">What needs attention</h2>
      <button type="button" onClick={() => setAttempt(n => n + 1)} className="inline-flex items-center gap-1 text-xs text-slate-600"><RefreshCw size={13} /> Refresh evidence</button></div>
    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">{cards.map(card => {
      const m = metrics[card.key];
      return <button key={card.key} onClick={card.go} className="group rounded-xl border border-slate-200 p-4 text-left hover:border-blue-500 focus-visible:ring-2 focus-visible:ring-blue-500">
        <span className="block text-sm font-medium text-slate-700">{card.label}</span>
        <span className="mt-2 block text-2xl font-bold text-slate-900">{m.value}</span>
        <span className={'mt-1 block text-xs ' + (m.unavailable ? 'text-red-700' : 'text-slate-600')}>{m.detail}</span>
        <span className="mt-3 flex items-center gap-1 text-xs font-semibold text-blue-700">{card.action}<ArrowRight size={14} /></span>
      </button>;
    })}</div>
    <p className="mt-2 text-xs text-slate-500">Counts describe saved evidence, not a legal coverage score or regulator approval.</p>
  </section>;
}
