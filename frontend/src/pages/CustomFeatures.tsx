import React, { useCallback, useEffect, useState } from 'react';
import { api } from '../lib/api';
import { useAuth } from '../hooks/useAuth';
import { useT, type TranslationKey } from '../lib/i18n';

type Row = Record<string, string | number | boolean | null>;
type Recipe = {
  id: string;
  title: string;
  request_text: string;
  spec: { status?: string; template?: string; schedule?: string } | null;
  recipe: { output: { from: string } } | null;
  trust_level: 'preview_only' | 'notify' | 'retired';
};
type Progress = { successful_previews: number; required_previews: number; eligible_for_approval: boolean };
type Output = { steps: Record<string, Row[] | number> };

const PATH = '/api/feature-builder';
const CARD = 'rounded-xl border border-slate-200 bg-white p-4';
const PRIMARY = 'rounded-lg bg-slate-800 px-3 py-2 text-sm font-medium text-white disabled:opacity-50';
const SECONDARY = 'rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-700 disabled:opacity-50';

const COLUMNS: Record<string, TranslationKey> = {
  product_name: 'feature.col.product', sku: 'feature.col.sku', total_qty: 'feature.col.quantity',
  weeks_remaining: 'feature.col.weeks', stock_status: 'feature.col.status', name: 'feature.col.customer',
  territory: 'feature.col.territory', last_order_date: 'feature.col.lastOrder', health_status: 'feature.col.status',
  current_balance: 'feature.col.balance',
};
const VALUES: Record<string, TranslationKey> = {
  low: 'feature.val.low', critical: 'feature.val.critical', out_of_stock: 'feature.val.out',
  dormant: 'feature.val.dormant', at_risk: 'feature.val.atRisk',
};
const GOALS: Record<string, TranslationKey> = {
  low_stock: 'feature.goal.low_stock', dormant_accounts: 'feature.goal.dormant_accounts', balances: 'feature.goal.balances',
};

function ResultTable({ output, from }: { output: Output; from: string }) {
  const { t } = useT();
  const data = output.steps[from];
  if (!Array.isArray(data)) return <p className="text-sm text-slate-700">{String(data ?? '')}</p>;
  if (data.length === 0) return <p className="text-sm text-slate-600">{t('feature.nothingFound')}</p>;
  const columns = Object.keys(data[0]);
  const show = (column: string, value: Row[string]) => {
    if (value === null || value === undefined || value === '') return '-';
    return /status$/.test(column) && VALUES[String(value)] ? t(VALUES[String(value)]) : String(value);
  };
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm text-slate-700">
        <thead><tr>{columns.map((c) => <th key={c} className="py-1 pr-4 font-medium">{COLUMNS[c] ? t(COLUMNS[c]) : c.replace(/_/g, ' ')}</th>)}</tr></thead>
        <tbody>
          {data.map((row, i) => (
            <tr key={i} className="border-t border-slate-100">
              {columns.map((c) => <td key={c} className="py-1 pr-4">{show(c, row[c])}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function FeatureCard({ item, isOwner, onChange }: { item: Recipe; isOwner: boolean; onChange: (item: Recipe) => void }) {
  const { t } = useT();
  const [progress, setProgress] = useState<Progress | null>(null);
  const [output, setOutput] = useState<Output | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const on = item.trust_level === 'notify';
  const url = `${PATH}/recipes/${item.id}`;

  useEffect(() => {
    if (!item.recipe || item.trust_level !== 'preview_only') return undefined;
    let current = true;
    api.get<{ progress: Progress | null }>(url)
      .then((reply) => { if (current) setProgress(reply.progress); })
      .catch(() => { /* The count reappears after the next test. */ });
    return () => { current = false; };
  }, [url, item.recipe, item.trust_level]);

  const act = async (work: () => Promise<void>) => {
    setBusy(true);
    setError('');
    try {
      await work();
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : t('feature.failed'));
    } finally {
      setBusy(false);
    }
  };
  const test = () => act(async () => {
    setOutput(null);
    const reply = await api.post<{ preview: { status: string; output: Output | null }; progress: Progress }>(`${url}/preview`, {});
    setProgress(reply.progress);
    if (reply.preview.status !== 'succeeded' || !reply.preview.output) throw new Error(t('feature.testFailed'));
    setOutput(reply.preview.output);
  });
  const run = () => act(async () => {
    setOutput(null);
    setOutput(await api.post<Output>(`${url}/run`, {}));
  });

  const goal = item.spec?.template ? GOALS[item.spec.template] : undefined;
  return (
    <article className={`${CARD} space-y-3`} data-testid={`feature-${item.id}`}>
      <div className="flex flex-wrap items-center gap-2">
        <h2 className="text-sm font-semibold text-slate-900">{goal ? t(goal) : item.title}</h2>
        <span className="rounded bg-slate-100 px-2 py-0.5 text-xs text-slate-700">
          {t(!item.recipe ? 'feature.state.design' : on ? 'feature.state.on' : item.trust_level === 'retired' ? 'feature.state.off' : 'feature.state.testing')}
        </span>
      </div>
      <p className="text-sm text-slate-600">{t('feature.asked')} {item.request_text}</p>
      {!item.recipe ? <p className="text-sm text-slate-600">{t('feature.designNote')}</p> : (
        <>
          {item.spec?.schedule && item.spec.schedule !== 'manual' && <p className="text-xs text-slate-600">{t('feature.scheduleNote')}</p>}
          {item.trust_level === 'preview_only' && progress && (
            <p className="text-xs text-slate-600">
              {t('feature.progress', { done: Math.min(progress.successful_previews, progress.required_previews), needed: progress.required_previews })}
            </p>
          )}
          {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
          {item.trust_level !== 'retired' && (
            <div className="flex flex-wrap gap-2">
              <button type="button" disabled={busy} className={PRIMARY} onClick={() => void (on ? run() : test())}>
                {t(busy ? 'feature.working' : on ? 'feature.run' : 'feature.test')}
              </button>
              {!on && isOwner && progress?.eligible_for_approval && (
                <button type="button" disabled={busy} className={SECONDARY}
                  onClick={() => void act(async () => onChange(await api.post<Recipe>(`${url}/approve`, {})))}>
                  {t('feature.approve')}
                </button>
              )}
              <button type="button" disabled={busy} className={SECONDARY}
                onClick={() => void act(async () => { onChange(await api.post<Recipe>(`${url}/retire`, {})); setOutput(null); })}>
                {t('feature.turnOff')}
              </button>
            </div>
          )}
          {!on && !isOwner && progress?.eligible_for_approval && <p className="text-xs text-slate-600">{t('feature.ownerApproves')}</p>}
          {output && <ResultTable output={output} from={item.recipe.output.from} />}
        </>
      )}
    </article>
  );
}

/** Ask for a small read-only list in plain words, test it, and have the owner approve it. */
export function CustomFeatures() {
  const { t } = useT();
  const { role } = useAuth();
  const [items, setItems] = useState<Recipe[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [request, setRequest] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    try {
      const reply = await api.get<{ recipes: Recipe[] }>(`${PATH}/recipes`);
      if (!Array.isArray(reply?.recipes)) throw new Error('incomplete');
      setItems(reply.recipes);
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }, []);
  useEffect(() => { void load(); }, [load]);

  const ask = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      const saved = await api.post<Recipe>(`${PATH}/requests`, { request: request.trim() });
      setItems((old) => [saved, ...(old ?? [])]);
      setRequest('');
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : t('feature.failed'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="h-full overflow-y-auto"><div className="mx-auto max-w-4xl space-y-4 p-4 sm:p-6">
      <header>
        <h1 className="text-xl font-bold text-slate-900">{t('nav.customFeatures')}</h1>
        <p className="mt-1 text-sm text-slate-600">{t('feature.intro')}</p>
      </header>
      <form onSubmit={ask} className={`${CARD} space-y-3`}>
        <label className="block text-sm font-medium text-slate-700">{t('feature.what')}
          <textarea required minLength={5} maxLength={1000} rows={2} aria-label={t('feature.what')} placeholder={t('feature.example')}
            className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-normal"
            value={request} onChange={(e) => setRequest(e.target.value)} />
        </label>
        {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
        <button type="submit" disabled={busy || request.trim().length < 5} className={PRIMARY}>{t(busy ? 'feature.working' : 'feature.create')}</button>
      </form>
      {failed ? (
        <p role="alert" className="text-sm text-red-700">
          {t('feature.unavailable')} <button type="button" className="underline" onClick={() => void load()}>{t('feature.retry')}</button>
        </p>
      ) : !items ? <p className="text-sm text-slate-500">{t('common.loading')}</p>
        : items.length === 0 ? <p className="text-sm text-slate-500">{t('feature.none')}</p>
          : items.map((item) => (
            <FeatureCard key={item.id} item={item} isOwner={role === 'owner'}
              onChange={(saved) => setItems((old) => (old ?? []).map((r) => (r.id === saved.id ? saved : r)))} />
          ))}
    </div></div>
  );
}
