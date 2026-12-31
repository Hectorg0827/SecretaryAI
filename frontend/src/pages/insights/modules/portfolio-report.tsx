import { useState } from 'react';
import type { InsightMeta } from '../registry';
import { api } from '../../../lib/api';
import { buttonClass } from '../brandPortfolio';
import { ErrorState, InsightShell, LoadingState, useInsight } from '../ui';

export const meta: InsightMeta = {
  slug: 'portfolio-report',
  title: 'Monthly portfolio report',
  description: 'One page on the health of the whole company: sales, margin, money owed, stock, goals and what is stuck.',
  group: 'Growth',
  roles: ['owner', 'manager'],
};

interface Report { month: string; generated_at: string; report_text: string }

export default function PortfolioReport() {
  const { data, error, loading, reload } = useInsight<{ report: Report | null }>('/api/leadership/portfolio-report');
  const [fresh, setFresh] = useState<Report | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const build = async () => {
    setBusy(true); setProblem(null);
    try { setFresh(await api.post<Report>('/api/leadership/portfolio-report/preview', {})); } catch (e) { setProblem(e instanceof Error ? e.message : 'The report could not be built.'); } finally { setBusy(false); }
  };
  const report = fresh ?? data?.report ?? null;
  return (
    <InsightShell title={meta.title} description={meta.description}>
      <button type="button" className={buttonClass} disabled={busy} onClick={() => void build()}>{busy ? 'Building…' : 'Build it with today’s numbers'}</button>
      {problem && <p role="alert" className="text-sm text-red-700">{problem}</p>}
      {loading && <LoadingState />}
      {error && !fresh && <ErrorState message={error} onRetry={reload} />}
      {!loading && !error && !report && <p className="text-sm text-slate-600">No monthly report yet. Build one now, or wait for the 1st.</p>}
      {report && <article className="rounded-xl border border-slate-200 bg-white p-5"><h2 className="font-semibold text-slate-900">{report.month}</h2><p className="mb-3 text-xs text-slate-500">Built {new Date(report.generated_at).toLocaleString()}</p><div className="whitespace-pre-wrap text-sm text-slate-800">{report.report_text}</div></article>}
    </InsightShell>
  );
}
