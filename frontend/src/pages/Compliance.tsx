import { useEffect, useState } from 'react';
import clsx from 'clsx';
import { CheckCircle2, AlertCircle, AlertTriangle } from 'lucide-react';
import { LionUIIcon, type LionUIIconKind } from '../components/lola/LionUIIcon';
import './compliance-premium.css';
import {
  api,
  ComplianceStatus,
  ComplianceAlert,
  ComplianceDeadline,
  StateLicense,
  BrandRegistration,
  FederalPermit,
} from '../lib/api';
import { AlertsPanel }             from '../components/compliance/AlertsPanel';
import { DeadlinesPanel }          from '../components/compliance/DeadlinesPanel';
import { ShipmentChecker }         from '../components/compliance/ShipmentChecker';
import { LicenseRegistry }         from '../components/compliance/LicenseRegistry';
import { ComplianceStatusBadge }   from '../components/compliance/ComplianceStatusBadge';
import { ComplianceSetupWizard }   from '../components/compliance/ComplianceSetupWizard';
import { useAuth } from '../hooks/useAuth';
import { clearViewCache, readViewCache, writeViewCache } from '../lib/viewCache';
import { PricePostingReviewPanel } from '../components/compliance/PricePostingReviewPanel';
import { RecallsPanel } from '../components/compliance/RecallsPanel';
import { MarketAccessPanel } from '../components/compliance/MarketAccessPanel';
import { ComplianceDepartmentPanel } from '../components/compliance/ComplianceDepartmentPanel';

// ─── Tab definitions ──────────────────────────────────────────────────────────

type TabId = 'status' | 'alerts' | 'deadlines' | 'licenses' | 'check' | 'price-posting' | 'department' | 'recalls' | 'market-access';

const TABS: { id: TabId; label: string; icon: LionUIIconKind }[] = [
  { id: 'status',    label: 'Overview',          icon: 'compliance' },
  { id: 'alerts',    label: 'Alerts',          icon: 'notification' },
  { id: 'deadlines', label: 'Deadlines',       icon: 'calendar' },
  { id: 'licenses',  label: 'Licenses',        icon: 'document' },
  { id: 'market-access', label: 'Market Access', icon: 'document' },
  { id: 'check',     label: 'Check Shipment',  icon: 'search' },
  { id: 'price-posting', label: 'Price Posting', icon: 'document' },
  { id: 'department', label: 'Taxes, Rules & New Products', icon: 'calendar' },
  { id: 'recalls',   label: 'Recalls',         icon: 'notification' },
];

// ─── State status grid ────────────────────────────────────────────────────────

function StateStatusGrid({ status }: { status: ComplianceStatus }) {
  const entries = Object.entries(status.state_status);
  if (entries.length === 0) {
    return (
      <div className="py-8 text-center text-slate-400 text-sm">
        No active states. Add state licenses to begin tracking compliance.
      </div>
    );
  }
  return (
    <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-6 gap-2 mt-4">
      {entries.map(([state, health]) => {
        const knownOk = health === 'ok';
        const icon =
          health === 'critical' ? <AlertCircle   size={12} className="text-red-500" />
          : health === 'warning' ? <AlertTriangle size={12} className="text-amber-500" />
          : knownOk ? <CheckCircle2 size={12} className="text-slate-500" /> : <AlertTriangle size={12} className="text-amber-500" />;
        const bg =
          health === 'critical' ? 'bg-red-50 border-red-200'
          : health === 'warning' ? 'bg-amber-50 border-amber-200'
          : knownOk ? 'bg-slate-50 border-slate-200' : 'bg-amber-50 border-amber-200';
        return (
          <div key={state} className={clsx('flex items-center gap-1.5 px-3 py-2 rounded-lg border text-sm font-medium', bg)}>
            {icon}
            {state}<span className="text-xs font-normal">{knownOk ? 'No recorded issues' : health === 'critical' ? 'Critical' : health === 'warning' ? 'Review' : 'Unknown'}</span>
          </div>
        );
      })}
    </div>
  );
}

// ─── Summary stat card ────────────────────────────────────────────────────────

function StatCard({ label, value, accent }: { label: string; value: number | string; accent?: string }) {
  return (
    <div className="bg-slate-50 rounded-xl p-4 text-center">
      <div className={clsx('text-2xl font-bold', accent ?? 'text-slate-800')}>{value}</div>
      <div className="text-xs text-slate-400 mt-0.5">{label}</div>
    </div>
  );
}

// ─── Main page ────────────────────────────────────────────────────────────────

type CachedComplianceSnapshot = {
  setupState: 'complete' | 'incomplete';
  status: ComplianceStatus | null;
  alerts: ComplianceAlert[];
  deadlines: ComplianceDeadline[];
  licenses: StateLicense[];
  brandRegs: BrandRegistration[];
  federalPermits: FederalPermit[];
};

export function Compliance() {
  const { role } = useAuth();
  // This tab reads pricing sources, which compliance staff may not open.
  const tabs = role === 'compliance' ? TABS.filter((tab) => tab.id !== 'price-posting') : TABS;
  const [activeTab, setActiveTab] = useState<TabId>('status');
  const cached = readViewCache<CachedComplianceSnapshot>('compliance:snapshot:v2');

  // Data state
  const [status, setStatus]               = useState<ComplianceStatus | null>(() => cached?.status ?? null);
  const [alerts, setAlerts]               = useState<ComplianceAlert[]>(() => cached?.alerts ?? []);
  const [deadlines, setDeadlines]         = useState<ComplianceDeadline[]>(() => cached?.deadlines ?? []);
  const [licenses, setLicenses]           = useState<StateLicense[]>(() => cached?.licenses ?? []);
  const [brandRegs, setBrandRegs]         = useState<BrandRegistration[]>(() => cached?.brandRegs ?? []);
  const [federalPermits, setFederalPermits] = useState<FederalPermit[]>(() => cached?.federalPermits ?? []);

  const [loadingStatus,   setLoadingStatus]   = useState(false);
  const [loadingAlerts,   setLoadingAlerts]   = useState(false);
  const [loadingDeadlines, setLoadingDeadlines] = useState(false);
  const [loadingLicenses, setLoadingLicenses] = useState(false);
  // Source failures are not empty registries or evidence of compliance.
  const [sourceErrors, setSourceErrors] = useState<string[]>([]);
  const markUnavailable = (source: string) => {
    clearViewCache('compliance:snapshot:v2');
    setSourceErrors((current) => current.includes(source) ? current : [...current, source]);
  };

  // Never present a green status before setup evidence has been loaded.
  const [setupState, setSetupState] = useState<'loading' | 'complete' | 'incomplete' | 'unavailable'>(
    () => cached?.setupState ?? 'loading',
  );

  // Setup wizard visibility is dismissible, unlike source completeness.
  const [showSetupWizard, setShowSetupWizard] = useState(false);

  function fetchLicenses(warm = false): Promise<{
    licenses: StateLicense[];
    brandRegs: BrandRegistration[];
    federalPermits: FederalPermit[];
  } | null> {
    if (!warm) setLoadingLicenses(true);
    return Promise.all([
      api.compliance.getLicenses(),
      api.compliance.getBrandRegistrations(),
      api.compliance.getFederalPermits(),
    ])
      .then(([lics, brands, fed]) => {
        const nextLics = lics as StateLicense[];
        const nextBrands = brands as BrandRegistration[];
        const nextFed = fed as FederalPermit[];
        setLicenses(nextLics);
        setBrandRegs(nextBrands);
        setFederalPermits(nextFed);
        return { licenses: nextLics, brandRegs: nextBrands, federalPermits: nextFed };
      })
      .catch(() => {
        setLicenses([]);
        setBrandRegs([]);
        setFederalPermits([]);
        markUnavailable('Licenses and permits');
        return null;
      })
      .finally(() => setLoadingLicenses(false));
  }

  function fetchAll(forceCold = false) {
    if (forceCold) clearViewCache('compliance:snapshot:v2');
    const warm = !forceCold && readViewCache<CachedComplianceSnapshot>('compliance:snapshot:v2') !== null;
    setSourceErrors([]);
    if (!warm) {
      setSetupState('loading');
      setStatus(null);
      setAlerts([]);
      setDeadlines([]);
      setLoadingStatus(true);
      setLoadingAlerts(true);
      setLoadingDeadlines(true);
    }

    const pSetup = api.compliance.getSetupStatus()
      .then((setup) => {
        if (typeof setup?.is_setup !== 'boolean') {
          setSetupState('unavailable');
          markUnavailable('Compliance setup');
          return null;
        }
        const resolved: 'complete' | 'incomplete' = setup.is_setup ? 'complete' : 'incomplete';
        setSetupState(resolved);
        return resolved;
      })
      .catch(() => {
        setSetupState('unavailable');
        markUnavailable('Compliance setup');
        return null;
      });

    const pStatus = api.compliance.getStatus()
      .then((s) => { setStatus(s); return { ok: true as const, value: s }; })
      .catch(() => {
        setStatus(null);
        markUnavailable('Compliance status');
        return { ok: false as const, value: null };
      })
      .finally(() => setLoadingStatus(false));

    const pAlerts = api.compliance.getAlerts()
      .then((a) => { setAlerts(a); return { ok: true as const, value: a }; })
      .catch(() => {
        if (warm) setAlerts([]);
        markUnavailable('Compliance alerts');
        return { ok: false as const, value: [] as ComplianceAlert[] };
      })
      .finally(() => setLoadingAlerts(false));

    const pDeadlines = api.compliance.getDeadlines()
      .then((d) => { setDeadlines(d); return { ok: true as const, value: d }; })
      .catch(() => {
        if (warm) setDeadlines([]);
        markUnavailable('Compliance deadlines');
        return { ok: false as const, value: [] as ComplianceDeadline[] };
      })
      .finally(() => setLoadingDeadlines(false));

    const pLicenses = fetchLicenses(warm);

    void Promise.all([pSetup, pStatus, pAlerts, pDeadlines, pLicenses]).then(
      ([resolvedSetup, resStatus, resAlerts, resDeadlines, resLicenses]) => {
        if (resolvedSetup && resStatus.ok && resAlerts.ok && resDeadlines.ok && resLicenses) {
          writeViewCache('compliance:snapshot:v2', {
            setupState: resolvedSetup,
            status: resStatus.value,
            alerts: resAlerts.value,
            deadlines: resDeadlines.value,
            ...resLicenses,
          });
        } else {
          clearViewCache('compliance:snapshot:v2');
        }
      },
    );
  }

  // Load on mount; retries re-check setup status as well as registry sources.
  useEffect(() => {
    fetchAll();
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const criticalCount = status?.critical_alerts ?? 0;
  const warningCount  = status?.warning_alerts ?? 0;

  const tabBadge = (id: TabId): number => {
    if (id === 'alerts')    return alerts.length;
    if (id === 'deadlines') return deadlines.length;
    if (id === 'licenses')  return licenses.length + brandRegs.length + federalPermits.length;
    return 0;
  };

  return (
    <div className="lionbi-compliance flex flex-col h-full bg-slate-50">
      {/* Setup wizard */}
      {showSetupWizard && (
        <ComplianceSetupWizard
          onDismiss={() => setShowSetupWizard(false)}
          onComplete={() => {
            setShowSetupWizard(false);
            fetchAll(true);
          }}
        />
      )}
      {/* Page header */}
      <div className="lionbi-compliance__header bg-white border-b border-slate-100 px-6 py-4 flex-shrink-0">
        <div className="flex items-center gap-3">
          <div className="w-9 h-9 rounded-lg bg-indigo-50 flex items-center justify-center">
            <LionUIIcon kind="compliance" size={20} className="text-indigo-600" />
          </div>
          <div>
            <h1 className="text-xl font-bold text-slate-900">Compliance Control Center</h1>
            <p className="text-sm text-slate-400 mt-0.5">
              Market access · licenses · products · obligations · shipment checks
            </p>
          </div>

          {/* Quick stats */}
          <div className="ml-auto flex items-center gap-3">
            <button type="button" onClick={() => setShowSetupWizard(true)}
              className="lionbi-compliance__setup rounded-lg border px-3 py-2 text-xs font-semibold transition-colors"
              aria-label="Open compliance setup">
              <LionUIIcon kind="settings" size={15} /> Setup
            </button>
            {status && status.overall !== 'ok' && (
              <ComplianceStatusBadge status={status.overall} />
            )}
            {status?.overall === 'ok' && setupState === 'complete' && sourceErrors.length === 0 && (
              <ComplianceStatusBadge status="ok" />
            )}
            {setupState === 'loading' && (
              <span role="status" className="rounded-lg bg-slate-100 px-3 py-1.5 text-xs font-semibold text-slate-700">
                Verifying setup
              </span>
            )}
            {setupState === 'incomplete' && (
              <span role="status" className="rounded-lg border border-amber-300 px-3 py-1.5 text-xs font-semibold text-amber-800">
                Setup incomplete · clearance not verified
              </span>
            )}
            {(setupState === 'unavailable' || sourceErrors.length > 0) && (
              <span role="status" className="rounded-lg border border-red-300 px-3 py-1.5 text-xs font-semibold text-red-700">
                Compliance evidence unavailable
              </span>
            )}
            {criticalCount > 0 && (
              <div className="flex items-center gap-1 text-red-600 text-sm font-semibold bg-red-50 px-3 py-1.5 rounded-lg">
                <AlertCircle size={14} />
                {criticalCount} critical
              </div>
            )}
            {warningCount > 0 && (
              <div className="flex items-center gap-1 text-amber-600 text-sm font-semibold bg-amber-50 px-3 py-1.5 rounded-lg">
                <AlertTriangle size={14} />
                {warningCount} warning
              </div>
            )}
          </div>
        </div>

        {/* Tabs */}
        <div className="lionbi-compliance__tabs flex gap-1 mt-4 overflow-x-auto pb-1">
          {tabs.map(({ id, label, icon }) => {
            const badge = tabBadge(id);
            return (
              <button
                key={id}
                data-active={activeTab === id}
                onClick={() => setActiveTab(id)}
                className={clsx(
                  'flex items-center gap-2 px-4 py-2 rounded-lg text-sm font-medium transition-colors',
                  activeTab === id
                    ? 'bg-blue-600 text-white'
                    : 'text-slate-500 hover:bg-slate-100 hover:text-slate-700',
                )}
              >
                <LionUIIcon kind={icon} size={15} />
                {label}
                {badge > 0 && (
                  <span className={clsx(
                    'px-1.5 py-0.5 rounded-full text-[10px] font-bold min-w-[18px] text-center leading-none',
                    activeTab === id
                      ? 'bg-white/20 text-white'
                      : id === 'alerts' && criticalCount > 0
                        ? 'bg-red-100 text-red-600'
                        : 'bg-slate-200 text-slate-600',
                  )}>
                    {badge}
                  </span>
                )}
              </button>
            );
          })}
        </div>
      </div>

      {setupState === 'incomplete' && (
        <div role="alert" className="mx-6 mt-3 rounded-lg border border-amber-300 bg-amber-50 p-3 text-sm text-amber-900">
          Compliance setup is incomplete. No recorded alerts does not mean regulatory approval.
          Confirm required products, licenses and permits in Setup before relying on the registry.
        </div>
      )}
      {sourceErrors.length > 0 && (
        <div role="alert" className="mx-6 mt-3 flex items-start justify-between gap-4 rounded-lg border border-red-300 bg-red-50 p-3 text-sm text-red-900">
          <span>
            Compliance evidence is unavailable ({sourceErrors.join(', ')}).
            No missing license or permit should be interpreted as a verified absence or clearance.
          </span>
          <button type="button" className="shrink-0 font-semibold underline" onClick={() => fetchAll(true)}>
            Retry
          </button>
        </div>
      )}
      {/* Tab content */}
      <div className="flex-1 overflow-auto">
        <div key={activeTab} className="lionbi-compliance__content bg-white min-h-full shadow-sm">

          {/* Status tab */}
          {activeTab === 'status' && (
            <div className="p-6">
              {loadingStatus ? (
                <div className="space-y-3">
                  {[1, 2, 3].map((i) => (
                    <div key={i} className="h-12 bg-slate-100 rounded-lg animate-pulse" />
                  ))}
                </div>
              ) : status ? (
                <>
                  <p className="mb-4 text-xs text-slate-500" role="note">
                    Registry status reflects internally recorded information, not independent verification by regulators.
                  </p>
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-4 mb-6">
                    <StatCard label="Active States" value={status.active_states} />
                    <StatCard label="Products" value={status.total_products} />
                    <StatCard
                      label="Critical Alerts"
                      value={status.critical_alerts}
                      accent={status.critical_alerts > 0 ? 'text-red-600' : undefined}
                    />
                    <StatCard
                      label="Due in 7 Days"
                      value={status.deadlines_due_7_days}
                      accent={status.deadlines_due_7_days > 0 ? 'text-amber-600' : undefined}
                    />
                  </div>
                  <div className="mb-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                    {([
                      ['market-access', 'Expand to a new state', 'Prepare vendor authorization or permit applications'],
                      ['department', 'Reconcile products & rules', 'Complete product files and confirm legal sources'],
                      ['check', 'Evaluate a shipment', 'Review registry evidence before release'],
                    ] as const).map(([id,title,detail]) => (
                      <button key={id} onClick={() => setActiveTab(id)} className="rounded-xl border border-slate-200 p-4 text-left hover:border-blue-500">
                        <span className="block text-sm font-semibold text-slate-900">{title}</span>
                        <span className="mt-1 block text-xs text-slate-600">{detail}</span>
                      </button>
                    ))}
                  </div>
                  <h2 className="text-sm font-semibold text-slate-700 uppercase tracking-wider mb-2">
                    State-by-State Status
                  </h2>
                  <StateStatusGrid status={status} />
                </>
              ) : (
                <div className="py-12 text-center text-slate-400 text-sm">
                  {sourceErrors.includes('Compliance status')
                    ? 'Compliance status unavailable. No clearance decision can be made.'
                    : 'No compliance data yet. Add licenses and products to get started.'}
                </div>
              )}
            </div>
          )}

          {/* Alerts tab */}
          {activeTab === 'alerts' && (
            sourceErrors.includes('Compliance alerts') ? <p className="p-6" role="status">Alert evidence unavailable. Retry the source before relying on this list.</p> : <AlertsPanel alerts={alerts} loading={loadingAlerts} />
          )}

          {/* Deadlines tab */}
          {activeTab === 'deadlines' && (
            sourceErrors.includes('Compliance deadlines') ? <p className="p-6" role="status">Deadline evidence unavailable. Retry the source before relying on this list.</p> : <DeadlinesPanel deadlines={deadlines} loading={loadingDeadlines} />
          )}

          {/* Licenses tab */}
          {activeTab === 'licenses' && (
            sourceErrors.includes('Licenses and permits') ? <p className="p-6" role="status">Registry evidence unavailable. Retry before viewing or changing records.</p> : <LicenseRegistry
              licenses={licenses}
              brandRegistrations={brandRegs}
              federalPermits={federalPermits}
              loading={loadingLicenses}
              onRefresh={() => {
                clearViewCache('compliance:snapshot:v2');
                void fetchLicenses(false);
              }}
            />
          )}

          {activeTab === 'market-access' && <MarketAccessPanel onProducts={() => setActiveTab('department')} onCheck={() => setActiveTab('check')} />}

          {/* Check Shipment tab */}
          {activeTab === 'check' && <ShipmentChecker loading={false} />}

          {/* Versioned regulatory-source review; no agency filing or price writes */}
          {activeTab === 'price-posting' && <PricePostingReviewPanel />}

          {/* Verified rulebook, calendar, product journey and excise drafts; never files */}
          {activeTab === 'department' && <ComplianceDepartmentPanel />}

          {activeTab === 'recalls' && <RecallsPanel />}
        </div>
      </div>
    </div>
  );
}
