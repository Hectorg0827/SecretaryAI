import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { NAV_AREAS } from '../lib/navigation';
import { findInsight } from './insights/registry';
import { ArrowUpRight, ChevronDown, LayoutDashboard } from 'lucide-react';
import { TopBar } from '../components/layout/TopBar';
import { StatStrip } from '../components/dashboard/StatStrip';
import { EmailInbox } from '../components/dashboard/EmailInbox';
import { SalesChart } from '../components/dashboard/SalesChart';
import { FollowUpNotes } from '../components/dashboard/FollowUpNotes';
import { AccountHealthPanel } from '../components/dashboard/AccountHealthPanel';
import { InventoryPanel } from '../components/dashboard/InventoryPanel';
import { PendingApprovals } from '../components/dashboard/PendingApprovals';
import { WorkflowStatusPanel } from '../components/dashboard/WorkflowStatusPanel';
import { ProactiveFeed } from '../components/dashboard/ProactiveFeed';
import { MorningBriefing } from '../components/dashboard/MorningBriefing';
import { WeeklyReport } from '../components/dashboard/WeeklyReport';
import { SkeletonCard } from '../components/ui/Skeleton';
import { api, DashboardSummary } from '../lib/api';
import { clearViewCache, readViewCache, writeViewCache } from '../lib/viewCache';
import { isQuickBooksNotConnected } from '../lib/quickbooks';
import { ConnectQuickBooks } from '../components/ui/ConnectQuickBooks';
import { verifiedDashboardSummary } from '../lib/sourceEvidence';
import { useAuth } from '../hooks/useAuth';
import { localeFor, tl, tr, useT } from '../lib/i18n';

export function Dashboard() {
  const { t, lang } = useT();
  const cachedSummary = readViewCache<DashboardSummary>('dashboard:summary');
  const [summary, setSummary]       = useState<DashboardSummary | null>(() => cachedSummary);
  const [needsQuickBooks, setNeedsQuickBooks] = useState(false);
  const [loading, setLoading]       = useState(() => cachedSummary === null);
  const [refreshing, setRefreshing] = useState(false);
  const [loadError, setLoadError]   = useState(false);
  const summaryRequest = useRef(0);
  const { role, hasPermission, canApprove } = useAuth();

  const loadSummary = useCallback(async (backgroundOnly = false) => {
    const requestId = ++summaryRequest.current;
    if (!backgroundOnly) setLoading(true);
    setLoadError(false);
    setNeedsQuickBooks(false);
    try {
      const s = verifiedDashboardSummary(await api.dashboard.summary());
      if (requestId !== summaryRequest.current) return;
      if (!s) throw new Error(tr('dash.summaryIncomplete'));
      writeViewCache('dashboard:summary', s);
      setSummary(s);
    } catch (error) {
      clearViewCache('dashboard:summary');
      if (requestId === summaryRequest.current) {
        setSummary(null);
        setNeedsQuickBooks(isQuickBooksNotConnected(error));
        setLoadError(true);
      }
    } finally {
      if (requestId === summaryRequest.current) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, []);

  useEffect(() => {
    const hasWarmCache = readViewCache<DashboardSummary>('dashboard:summary') !== null;
    void loadSummary(hasWarmCache);
    const requestTracker = summaryRequest;
    return () => { requestTracker.current++; };
  }, [loadSummary]);

  const handleRefresh = () => {
    // This is intentionally a READ ONLY reload. POST /dashboard/refresh
    // queues a dedicated snapshot worker which may not be provisioned.
    setRefreshing(true);
    void loadSummary();
  };

  const accounts = summary?.accounts ?? null;
  const alerts   = summary?.inventory_alerts ?? [];

  const showEmailInbox    = hasPermission('trigger_actions');   // owner, manager
  const showSalesChart    = hasPermission('view_financials');   // owner, manager
  const showAccountHealth = hasPermission('view_all') || hasPermission('view_customers'); // owner, manager, back_office
  const showInventory     = hasPermission('view_inventory') || hasPermission('view_all'); // all except viewer
  const showApprovals     = canApprove;                         // owner, manager
  const showNotes         = hasPermission('view_all'); // per-rep notes lack a scoped backend contract

  // Build stat tiles based on what this role can see
  const statItems = summary ? [
    ...(showEmailInbox    ? [{ label: t('dash.unreadEmails'),    value: summary.unread_emails === null ? t('dash.unavailable') : summary.unread_emails_capped ? `${summary.unread_emails}+` : summary.unread_emails,     accent: 'blue'    as const }] : []),
    ...(showApprovals     ? [{ label: t('dash.pendingApprovals'),value: summary.pending_actions ?? t('dash.unavailable'),   accent: 'amber'   as const }] : []),
    ...(showAccountHealth && accounts ? [{ label: t('dash.accountsAtRisk'), value: accounts.at_risk + accounts.dormant, accent: 'red' as const }] : []),
    ...(showInventory     ? [{ label: t('dash.inventoryAlerts'), value: alerts.length,                            accent: 'amber'   as const }] : []),
  ] : [];

  // Same existing Insights route audience; this link grants no new access.
  const showLibrary = NAV_AREAS.find((area) => area.id === 'reports')?.pages.find((page) => page.to === '/insights')?.roles.includes(role) ?? false;
  const showBriefing = role === 'owner' || role === 'manager';
  const quickReports = showLibrary ? [
    { slug: 'sales-report', label: tl('Sales detail', 'Detalle de ventas') },
    { slug: 'goals-and-watch', label: tl('Goals & progress', 'Metas y progreso') },
    { slug: 'receivables', label: tl('Receivables', 'Cuentas por cobrar') },
  ].filter(({ slug }) => Boolean(findInsight(slug, role))) : [];

  return (
    <div className="flex flex-col h-full overflow-hidden bg-slate-50">
      {/* Top bar */}
      <TopBar />

      <div className="flex-1 min-h-0 overflow-y-auto">
      <header className="mx-auto flex w-full max-w-[1440px] flex-wrap items-center justify-between gap-3 px-4 pt-5 sm:px-6">
        <div>
          <h1 className="flex items-center gap-2 text-2xl font-bold tracking-tight text-slate-900">
            <LayoutDashboard size={22} className="text-amber-700" aria-hidden="true" />
            {t('nav.dashboard')}
          </h1>
          <p className="mt-1 text-sm text-slate-600">{tl('Business performance and priorities', 'Rendimiento y prioridades del negocio')}</p>
        </div>
        {showLibrary && <Link to="/insights" className="inline-flex min-h-10 items-center gap-2 rounded-lg border border-slate-300 bg-white px-4 text-sm font-semibold text-slate-800 hover:bg-slate-50">
          {t('nav.insights')} <ArrowUpRight size={16} aria-hidden="true" />
        </Link>}
      </header>
      {/* Cache freshness banner */}
      {!loading && summary && (
        <div className="mx-auto flex w-full max-w-[1440px] flex-wrap items-center gap-2 px-4 pt-3 text-xs text-slate-600 sm:px-6">
          {summary.generated_at ? (
            <span>
              {t('dash.dataAsOf', { time: new Date(summary.generated_at).toLocaleString(localeFor(lang)) })}
            </span>
          ) : (
            <span>{t('dash.noTimestamp')}</span>
          )}
          {summary.snapshot_stale !== false && <span className="font-semibold text-amber-800" role="alert">
            {summary.snapshot_stale ? t('dash.stale') : t('dash.unverified')} — {t('dash.historical')}
          </span>}
          <button
            onClick={handleRefresh}
            disabled={refreshing}
            className="ml-1 underline hover:text-slate-600 disabled:opacity-50"
          >
            {refreshing ? t('dash.reloading') : t('dash.reload')}
          </button>
        </div>
      )}

      {/* KPI strip */}
      {loading ? (
        <div className="mx-auto w-full max-w-[1440px] px-4 pt-4 sm:px-6">
          <div className="h-20 bg-white rounded-xl border border-slate-100 animate-pulse" />
        </div>
      ) : statItems.length > 0 ? (
        <div className="mx-auto w-full max-w-[1440px] px-4 pt-4 sm:px-6">
          <StatStrip stats={statItems} />
        </div>
      ) : null}

      {/* Main grid */}
      <div className="mx-auto w-full max-w-[1440px] px-4 pb-6 pt-4 sm:px-6">
        {needsQuickBooks && <ConnectQuickBooks />}
        {loadError && !needsQuickBooks && <div role="alert" className="mb-4 rounded-xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-900">
          {t('dash.loadError')}
          <button onClick={handleRefresh} className="ml-2 inline-flex min-h-6 items-center underline font-semibold" disabled={refreshing}>{t('common.retry')}</button>
        </div>}
        {role === 'sales_rep' && <div role="status" className="mb-4 rounded-xl border border-blue-200 bg-blue-50 p-4 text-sm text-blue-900">
          {t('dash.salesRepNote')}
        </div>}
        {!loading && summary && showAccountHealth && !accounts && <div role="status" className="mb-4 rounded-xl border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
          {t('dash.noAccountTotals')}
        </div>}
        {quickReports.length > 0 && <nav aria-label={tl('Quick reports', 'Informes rápidos')} className="mb-4 flex flex-wrap gap-2">
          {quickReports.map(({ slug, label }) => <Link key={slug} to={`/insights/${slug}`} className="inline-flex min-h-9 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 text-xs font-semibold text-slate-800 hover:bg-slate-50">
            {label}<ArrowUpRight size={14} aria-hidden="true" />
          </Link>)}
        </nav>}
        {/* Prioritize the existing financial chart. Do not change its audience or query. */}
        <div className={showSalesChart ? 'grid items-start gap-4 lg:grid-cols-3' : 'space-y-4'}>
          {showSalesChart && <section aria-label={tl('Sales performance', 'Rendimiento de ventas')} className="min-w-0 lg:col-span-2">
            <SalesChart />
          </section>}
          <section aria-label={tl('Business health', 'Salud del negocio')} className="min-w-0 space-y-4">
            {loading ? <SkeletonCard lines={4} /> : <>
              {summary && showAccountHealth && accounts && <AccountHealthPanel summary={accounts} />}
              {summary && showInventory && <InventoryPanel alerts={alerts} unassessedCount={summary.inventory_unassessed} countErrors={showEmailInbox || showSalesChart ? summary.inventory_count_errors : undefined} />}
              {showApprovals && <PendingApprovals />}
              {(showEmailInbox || showSalesChart) && <ProactiveFeed />}
            </>}
          </section>
        </div>
        {showBriefing && (
          <details className="group mt-4 rounded-xl border border-slate-200 bg-white">
            <summary className="flex min-h-12 cursor-pointer list-none items-center justify-between gap-2 px-4 py-3 text-sm font-semibold text-slate-900">
              {tl('Morning briefing & weekly report', 'Resumen matutino e informe semanal')}
              <ChevronDown size={18} className="transition-transform group-open:rotate-180" aria-hidden="true" />
            </summary>
            <div className="space-y-5 border-t border-slate-100 p-4">
              <MorningBriefing needsQuickBooks={needsQuickBooks} />
              <WeeklyReport />
            </div>
          </details>
        )}
        {(showEmailInbox || showApprovals || showNotes) && (
          <details className="group mt-4 rounded-xl border border-slate-200 bg-white">
            <summary className="flex min-h-12 cursor-pointer list-none items-center justify-between gap-2 px-4 py-3 text-sm font-semibold text-slate-900">
              {tl('Work and follow-ups', 'Trabajo y seguimientos')}
              <ChevronDown size={18} className="transition-transform group-open:rotate-180" aria-hidden="true" />
            </summary>
            <div className="grid gap-4 border-t border-slate-100 p-4 lg:grid-cols-2">
              {showEmailInbox && <EmailInbox />}
              {!loading && showApprovals && <WorkflowStatusPanel />}
              {!loading && showNotes && <FollowUpNotes />}
            </div>
          </details>
        )}
      </div>
      </div>

    </div>
  );
}
