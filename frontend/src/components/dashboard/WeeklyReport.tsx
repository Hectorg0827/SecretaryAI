import { useCallback, useEffect, useRef, useState } from 'react';
import { api, type WeeklyReportResponseV1, type WeeklyReportRunV1 } from '../../lib/api';
import { verifiedWeeklyReport } from '../../lib/sourceEvidence';
import { formatCurrency, formatDate, formatNumber, localeFor, useT, type Lang, type TranslationKey } from '../../lib/i18n';

type WeeklyState = { status: 'loading' | 'ready' | 'unavailable'; data: WeeklyReportResponseV1 | null };

const FAILURE_TEXT: Record<NonNullable<WeeklyReportRunV1['reason']>, TranslationKey> = {
  source_unavailable: 'weekly.reason.source_unavailable',
  generation_failed: 'weekly.reason.generation_failed',
  storage_failed: 'weekly.reason.storage_failed',
};

/** A YYYY-MM-DD calendar date shown as that same day in every time zone. */
function day(lang: Lang, value: string): string {
  const [y, m, d] = value.split('-').map(Number);
  return formatDate(lang, new Date(y, m - 1, d), { month: 'short', day: 'numeric', year: 'numeric' });
}

function week(lang: Lang, start: string, end: string): string {
  return `${day(lang, start)} – ${day(lang, end)}`;
}

/** Owner/manager weekly leadership report, written each Sunday morning. */
export function WeeklyReport() {
  const { t, lang } = useT();
  const money = (value: number) => formatCurrency(lang, value);
  const num = (value: number) => formatNumber(lang, value);
  const [state, setState] = useState<WeeklyState>({ status: 'loading', data: null });
  const requestEpoch = useRef(0);

  const load = useCallback(async () => {
    const requestId = ++requestEpoch.current;
    setState({ status: 'loading', data: null });
    try {
      const data = verifiedWeeklyReport(await api.briefing.weekly());
      if (!data) throw new Error('Weekly report contract mismatch');
      if (requestId === requestEpoch.current) setState({ status: 'ready', data });
    } catch {
      if (requestId === requestEpoch.current) setState({ status: 'unavailable', data: null });
    }
  }, []);

  useEffect(() => {
    void load();
    const tracker = requestEpoch;
    return () => { tracker.current++; };
  }, [load]);

  const report = state.data?.report ?? null;
  const run = state.data?.last_run ?? null;
  // A failed run only matters if it is newer than the report on screen.
  const failedRun = run && run.status === 'failed' && (!report || run.period_end > report.period_end) ? run : null;
  const f = report?.figures;

  return <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm space-y-3" aria-labelledby="weekly-report-heading">
    <div className="flex flex-wrap items-start justify-between gap-2">
      <div>
        <h2 id="weekly-report-heading" className="text-lg font-bold text-slate-900">{t('weekly.title')}</h2>
        <p className="text-xs text-slate-600">{t('weekly.subtitle')}</p>
      </div>
      <button type="button" onClick={() => void load()} disabled={state.status === 'loading'}
        className="text-xs rounded-full border border-slate-300 px-3 py-1 text-slate-700 hover:bg-slate-100 disabled:opacity-50">
        {state.status === 'loading' ? t('common.loading') : t('common.refresh')}
      </button>
    </div>

    {state.status === 'loading' && <p className="text-sm text-slate-600" role="status">{t('weekly.loading')}</p>}

    {state.status === 'unavailable' && <div role="alert" className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">
      {t('weekly.unavailable')}
    </div>}

    {failedRun && <div role="alert" className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">
      {t('weekly.failed', {
        week: week(lang, failedRun.period_start, failedRun.period_end),
        reason: t(FAILURE_TEXT[failedRun.reason ?? 'source_unavailable']),
      })}
      {report && <span className="block mt-1">{t('weekly.showingLatest')}</span>}
    </div>}

    {state.status === 'ready' && !report && !failedRun && <p className="text-sm text-slate-700">
      {t('weekly.firstPending')}
    </p>}

    {report && f && <article className="space-y-2">
      <p className="text-xs font-semibold text-slate-700">
        {t('weekly.weekOf', { week: week(lang, report.period_start, report.period_end) })}
        {report.generated_at && <> · {t('weekly.prepared', { time: new Date(report.generated_at).toLocaleString(localeFor(lang)) })}</>}
      </p>
      <div className="whitespace-pre-wrap text-sm text-slate-800">{report.report_text}</div>
      <p className="pt-2 border-t border-slate-100 text-[11px] text-slate-600">
        {t('weekly.basedOn', {
          salesThis: money(f.sales_this_week), invoicesThis: num(f.invoices_this_week),
          salesPrior: money(f.sales_prior_week), invoicesPrior: num(f.invoices_prior_week),
          atRisk: num(f.accounts_at_risk), dormant: num(f.accounts_dormant), total: num(f.accounts_total),
          critical: num(f.inventory_critical), low: num(f.inventory_low),
        })}
      </p>
    </article>}
  </section>;
}
