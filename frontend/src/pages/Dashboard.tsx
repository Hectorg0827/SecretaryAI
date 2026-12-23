import React, { useCallback, useEffect, useRef, useState } from 'react';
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
import { ChatDrawer } from '../components/chat/ChatDrawer';
import { SkeletonCard } from '../components/ui/Skeleton';
import { api, DashboardSummary } from '../lib/api';
import { isQuickBooksNotConnected } from '../lib/quickbooks';
import { ConnectQuickBooks } from '../components/ui/ConnectQuickBooks';
import { verifiedDashboardSummary } from '../lib/sourceEvidence';
import { useAuth } from '../hooks/useAuth';
import { localeFor, tr, useT } from '../lib/i18n';

export function Dashboard() {
  const { t, lang } = useT();
  const [summary, setSummary]       = useState<DashboardSummary | null>(null);
  const [needsQuickBooks, setNeedsQuickBooks] = useState(false);
  const [loading, setLoading]       = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [loadError, setLoadError]   = useState(false);
  const summaryRequest = useRef(0);
  const { role, hasPermission, canApprove, canAccessChat } = useAuth();

  const loadSummary = useCallback(async () => {
    const requestId = ++summaryRequest.current;
    setLoading(true);
    setLoadError(false);
    setNeedsQuickBooks(false);
    try {
      const s = verifiedDashboardSummary(await api.dashboard.summary());
      if (requestId !== summaryRequest.current) return;
      if (!s) throw new Error(tr('dash.summaryIncomplete'));
      setSummary(s);
    } catch (error) {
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
    void loadSummary();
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
    ...(showEmailInbox    ? [{ label: t('dash.unreadEmails'),    value: summary.unread_emails ?? t('dash.unavailable'),     accent: 'blue'    as const }] : []),
    ...(showApprovals     ? [{ label: t('dash.pendingApprovals'),value: summary.pending_actions ?? t('dash.unavailable'),   accent: 'amber'   as const }] : []),
    ...(showAccountHealth && accounts ? [{ label: t('dash.accountsAtRisk'), value: accounts.at_risk + accounts.dormant, accent: 'red' as const }] : []),
    ...(showInventory     ? [{ label: t('dash.inventoryAlerts'), value: alerts.length,                            accent: 'amber'   as const }] : []),
  ] : [];

  // Determine layout: use two-column layout only if there's left-column content
  const hasLeftColumn = showEmailInbox || showSalesChart;

  return (
    <div className="flex flex-col h-full overflow-hidden bg-slate-50">
      {/* Top bar */}
      <TopBar />

      {/* Cache freshness banner */}
      {!loading && summary && (
        <div className="px-6 pt-3 flex flex-wrap items-center gap-2 text-xs text-slate-500">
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
        <div className="px-6 pt-4">
          <div className="h-20 bg-white rounded-xl border border-slate-100 animate-pulse" />
        </div>
      ) : statItems.length > 0 ? (
        <div className="px-6 pt-4">
          <StatStrip stats={statItems} />
        </div>
      ) : null}

      {/* Main grid */}
      <div className="flex-1 overflow-y-auto px-4 sm:px-6 pb-6 pt-4">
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
        {(role === 'owner' || role === 'manager') && (
          <div className="mb-5 space-y-5">
            <MorningBriefing needsQuickBooks={needsQuickBooks} />
            <WeeklyReport />
          </div>
        )}
        {hasLeftColumn ? (
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-4 min-h-0">
            {/* Column 1: Email + Sales */}
            <div className="lg:col-span-2 space-y-4">
              {showEmailInbox && <EmailInbox />}
              {showSalesChart && <SalesChart />}
            </div>

            {/* Column 2: Right widgets */}
            <div className="space-y-4">
              {loading ? (
                <>
                  <SkeletonCard lines={4} />
                  <SkeletonCard lines={4} />
                  <SkeletonCard lines={3} />
                </>
              ) : (
                <>
                  {summary && showAccountHealth && accounts && <AccountHealthPanel summary={accounts} />}
                  <ProactiveFeed />
                  {summary && showInventory     && <InventoryPanel alerts={alerts} unassessedCount={summary.inventory_unassessed} />}
                  {showApprovals     && <PendingApprovals />}
                  {showApprovals     && <WorkflowStatusPanel />}
                  {showNotes         && <FollowUpNotes />}
                </>
              )}
            </div>
          </div>
        ) : (
          /* Reduced layout for sales_rep / back_office / viewer — single column */
          <div className="max-w-xl space-y-4">
            {loading ? (
              <>
                <SkeletonCard lines={4} />
                <SkeletonCard lines={4} />
              </>
            ) : (
              <>
                {summary && showAccountHealth && accounts && <AccountHealthPanel summary={accounts} />}
                {summary && showInventory     && <InventoryPanel alerts={alerts} unassessedCount={summary.inventory_unassessed} />}
                {showNotes         && <FollowUpNotes />}
              </>
            )}
          </div>
        )}
      </div>

      {/* Floating live chat drawer — hidden for viewer */}
      {canAccessChat && <ChatDrawer />}
    </div>
  );
}
