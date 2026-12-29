import { useEffect, useRef, useState } from 'react';
import { LionUIIcon } from './components/lola/LionUIIcon';
import './lion-workspace.css';
import { BrowserRouter, Routes, Route, Navigate, Link } from 'react-router-dom';
import { Toaster } from 'react-hot-toast';
import { Sidebar } from './components/layout/Sidebar';
import { LionBrand } from './components/lola/LionBrand';
import { AutomationPausedIndicator } from './components/safety/AutomationPausedIndicator';
import { AccountNotices } from './components/layout/AccountNotices';
import { LolaFloatingAssistant } from './components/layout/LolaFloatingAssistant';
import { AreaTabs } from './components/layout/AreaTabs';
import { AllTools } from './pages/AllTools';
import { Dashboard } from './pages/Dashboard';
import { LolaHome } from './pages/LolaHome';
import { Accounts } from './pages/Accounts';
import { Inventory } from './pages/Inventory';
import { Settings } from './pages/Settings';
import { Login } from './pages/Login';
import { Register } from './pages/Register';
import { AcceptInvite } from './pages/AcceptInvite';
import { ChangePassword, ForgotPassword, ResetPassword, VerifyEmail } from './pages/PasswordSecurity';
import Inbox from './pages/Inbox';
import EmailInbox from './pages/EmailInbox';
import Work from './pages/Work';
import { Logistics } from './pages/Logistics';
import { Compliance } from './pages/Compliance';
import { Connectors } from './pages/Connectors';
import { AuditLog } from './pages/AuditLog';
import { AdminDiag } from './pages/AdminDiag';
import { Insights } from './pages/Insights';
import { FinanceWorkspace } from './pages/FinanceWorkspace';
import { Tasks } from './pages/Tasks';
import { Knowledge } from './pages/Knowledge';
import { OnboardingPage } from './pages/OnboardingPage';
import { FinancePlanning } from './pages/FinancePlanning';
import { BillBacks } from './pages/BillBacks';
import { CustomFeatures } from './pages/CustomFeatures';
import { TeamLink } from './pages/TeamLink';
import { SalesDesk } from './pages/SalesDesk';
import { PricingDesk } from './pages/PricingDesk';
import { RateChanges } from './pages/RateChanges';
import { ModuleGuard, PrivateRoute, RoleGuard } from './components/auth/RouteGuards';
import { CompanySetup } from './pages/CompanySetup';
import { useT, tl } from './lib/i18n';
import { api } from './lib/api';
import { useAuth } from './hooks/useAuth';
import { VerifiedOverview } from './pages/insights/VerifiedOverview';
import { ReportStudio } from './pages/insights/ReportStudio';
import { preferenceKey } from './pages/insights/ReportCommandCenter';
import { syncLanguageWithServer, clearPendingLanguage } from './lib/i18n/sync';

function RoleHome() {
  // The new Lion BI entry point is Lola. Sensitive data remains guarded by
  // the existing backend scopes; legacy operational screens are untouched.
  return <LolaHome />;
}

/** Shell with sidebar + main area — only shown for authenticated routes. */
function AppShell({ verifiedReports }: { verifiedReports: boolean }) {
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const { t } = useT();

  // Signed in: align this device with the language saved on the profile.
  useEffect(() => { void syncLanguageWithServer(); }, []);

  const menuButtonRef = useRef<HTMLButtonElement>(null);
  const openedRef = useRef(false);

  // Keyboard focus must stay inside the mobile modal navigation. Closing it
  // restores focus to the opener, rather than stranding it on an inert link.
  useEffect(() => {
    if (!mobileMenuOpen) {
      if (openedRef.current) menuButtonRef.current?.focus();
      openedRef.current = false;
      return;
    }
    openedRef.current = true;
    const sidebar = document.getElementById('secretaryai-sidebar');
    const closeButton = sidebar?.querySelector<HTMLButtonElement>('[data-mobile-close]');
    closeButton?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        setMobileMenuOpen(false);
        return;
      }
      if (event.key !== 'Tab' || !sidebar) return;
      const focusable = Array.from(
        sidebar.querySelectorAll<HTMLElement>('button:not([disabled]), a[href], summary'),
      ).filter((element) => element.getClientRects().length > 0
        // Browsers still report a box for controls inside a closed section.
        && (element.tagName === 'SUMMARY' || !element.closest('details:not([open])')));
      if (!focusable.length) {
        event.preventDefault();
        return;
      }
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [mobileMenuOpen]);

  useEffect(() => {
    const desktop = window.matchMedia('(min-width: 768px)');
    const dismissOnDesktop = () => {
      if (desktop.matches) setMobileMenuOpen(false);
    };
    desktop.addEventListener('change', dismissOnDesktop);
    return () => desktop.removeEventListener('change', dismissOnDesktop);
  }, []);

  return (
    <div className="flex h-dvh flex-col bg-canvas overflow-hidden md:flex-row">
      {/* Navigation stays a real landmark on mobile; drawer is closed by default. */}
      <header className="flex h-14 flex-shrink-0 items-center gap-3 border-b border-line bg-canvas px-4 md:hidden">
        <button
          type="button"
          aria-label={t('shell.openNavigation')}
          aria-expanded={mobileMenuOpen}
          aria-controls="secretaryai-sidebar"
          ref={menuButtonRef}
          onClick={() => setMobileMenuOpen(true)}
          className="rounded-lg p-2 text-ink hover:bg-hover"
        >
          <LionUIIcon kind="menu" size={20} />
        </button>
        <div className="w-[108px] min-w-0"><LionBrand /></div>
      </header>
      <Sidebar mobileOpen={mobileMenuOpen} onMobileClose={() => setMobileMenuOpen(false)} />
      <main className="lion-workspace flex min-h-0 min-w-0 flex-1 flex-col overflow-hidden">
        <AutomationPausedIndicator />
        <AccountNotices />
        <AreaTabs />
        <div className="min-h-0 flex-1 overflow-hidden">
        <Routes>
          <Route path="/" element={<RoleHome />} />
          {/* Lists only what the signed-in role may open. */}
          <Route path="/tools" element={<AllTools />} />
          <Route path="/dashboard" element={<Dashboard />} />
          {/* Team workspace: every staff role; the API re-checks role and company. */}
          <Route path="/tasks" element={<RoleGuard roles={['owner', 'manager', 'sales_rep', 'back_office', 'warehouse', 'compliance', 'accounting', 'finance_controller', 'ar_specialist', 'ap_specialist', 'pricing_billbacks']}><Tasks /></RoleGuard>} />
          <Route path="/knowledge" element={<RoleGuard roles={['owner', 'manager', 'sales_rep', 'back_office', 'warehouse', 'compliance', 'accounting', 'finance_controller', 'ar_specialist', 'ap_specialist', 'pricing_billbacks']}><Knowledge /></RoleGuard>} />
          <Route path="/onboarding" element={<RoleGuard roles={['owner', 'manager', 'sales_rep', 'back_office', 'warehouse', 'compliance', 'accounting', 'finance_controller', 'ar_specialist', 'ap_specialist', 'pricing_billbacks']}><OnboardingPage /></RoleGuard>} />
          <Route path="/finance" element={
            <RoleGuard roles={['owner', 'manager', 'finance_controller', 'ar_specialist', 'ap_specialist', 'pricing_billbacks', 'accounting']}>
              <FinanceWorkspace />
            </RoleGuard>
          } />
          <Route path="/finance/planning" element={
            <RoleGuard roles={['owner', 'manager', 'finance_controller', 'ar_specialist', 'ap_specialist', 'pricing_billbacks']}>
              <FinancePlanning />
            </RoleGuard>
          } />
          <Route path="/bill-backs" element={<RoleGuard roles={['owner', 'manager', 'pricing_billbacks', 'finance_controller', 'ap_specialist']}><BillBacks /></RoleGuard>} />
          <Route
            path="/email"
            element={
              <RoleGuard roles={['owner', 'manager']}>
                <EmailInbox />
              </RoleGuard>
            }
          />
          <Route
            path="/inbox"
            element={
              <RoleGuard roles={['owner', 'manager', 'sales_rep', 'back_office']}>
                <Inbox />
              </RoleGuard>
            }
          />
          <Route
            path="/work"
            element={
              <RoleGuard roles={['owner', 'manager', 'sales_rep', 'back_office']}>
                <Work />
              </RoleGuard>
            }
          />
          {/* Legacy bookmarks converge on the single Lola Home entry point. */}
          <Route path="/chat" element={<Navigate to="/" replace />} />
          <Route
            path="/accounts"
            element={
              <RoleGuard roles={['owner', 'manager', 'back_office']}>
                <Accounts />
              </RoleGuard>
            }
          />
          <Route
            path="/sales-desk"
            element={
              <RoleGuard roles={['owner', 'manager', 'sales_rep', 'back_office']}>
                <SalesDesk />
              </RoleGuard>
            }
          />
          <Route path="/pricing" element={<RoleGuard roles={['owner', 'manager', 'pricing_billbacks', 'compliance', 'finance_controller']}><PricingDesk /></RoleGuard>} />
          <Route path="/rate-changes" element={<RoleGuard roles={['owner', 'manager', 'pricing_billbacks', 'compliance', 'finance_controller']}><RateChanges /></RoleGuard>} />
          <Route
            path="/inventory"
            element={
              <RoleGuard roles={['owner', 'manager', 'sales_rep', 'back_office', 'warehouse']}>
                <Inventory />
              </RoleGuard>
            }
          />
          <Route
            path="/settings"
            element={
              <RoleGuard roles={['owner', 'manager']}>
                <Settings />
              </RoleGuard>
            }
          />
          {/* Every active team member can ask and answer; the server re-checks each request. */}
          <Route path="/team-link" element={<TeamLink />} />
          <Route
            path="/custom-features"
            element={
              <RoleGuard roles={['owner', 'manager']}>
                <CustomFeatures />
              </RoleGuard>
            }
          />
          <Route path="/company-setup" element={<RoleGuard roles={['owner', 'manager']}><CompanySetup /></RoleGuard>} />
          <Route path="/account-security" element={<ChangePassword />} />
          <Route
            path="/logistics"
            element={
              // Back office runs purchasing and receiving; approvals stay owner/manager
              // inside the page and on the server.
              <ModuleGuard module="logistics">
                <RoleGuard roles={['owner', 'manager', 'back_office', 'warehouse']}>
                  <Logistics />
                </RoleGuard>
              </ModuleGuard>
            }
          />
          <Route
            path="/compliance"
            element={
              <ModuleGuard module="compliance">
                <RoleGuard roles={['owner', 'manager', 'compliance']}>
                  <Compliance />
                </RoleGuard>
              </ModuleGuard>
            }
          />
          <Route
            path="/connectors"
            element={
              <RoleGuard roles={['owner', 'manager']}>
                <Connectors />
              </RoleGuard>
            }
          />
          <Route
            path="/audit-log"
            element={
              <RoleGuard roles={['owner', 'manager']}>
                <AuditLog />
              </RoleGuard>
            }
          />
          <Route
            path="/admin"
            element={
              <RoleGuard roles={['owner', 'manager']}>
                <AdminDiag />
              </RoleGuard>
            }
          />
          {['/insights', '/insights/:slug'].map((path) => (
            <Route
              key={path}
              path={path}
              element={
                <RoleGuard roles={['owner', 'manager', 'sales_rep', 'back_office', 'pricing_billbacks']}>
                  <Insights verified={verifiedReports} />
                </RoleGuard>
              }
            />
          ))}
          {/* Catch-all → dashboard */}
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
        </div>
      </main>
      <LolaFloatingAssistant />
    </div>
  );
}

/** No legacy panels, sidebar, cached reports, or Lola mounted in the pilot shell. */
function VerifiedReportShell() {
  useT();
  const { canViewFinancials } = useAuth();
  const identity = preferenceKey(localStorage.getItem('secretary_token') ?? '');
  const landing = canViewFinancials ? '/insights/secure-overview' : '/insights/report-studio';
  const [signingOut,setSigningOut] = useState(false);
  return <div className="flex min-h-dvh flex-col bg-canvas">
    <header className="flex flex-wrap items-center gap-3 border-b border-line bg-white px-4 py-3">
      <div className="w-36"><LionBrand /></div>
      <nav className="flex flex-wrap gap-3 text-sm font-medium">
        {canViewFinancials && <Link to="/insights/secure-overview">{tl('Command center','Centro de control')}</Link>}
        <Link to="/insights/report-studio">{tl('Report Studio','Estudio de informes')}</Link>
        <Link to="/account-security">{tl('Account security','Seguridad de cuenta')}</Link>
      </nav>
      <button type="button" disabled={signingOut} className="ml-auto rounded border border-line px-3 py-2 text-sm" onClick={()=>{setSigningOut(true);void api.auth.logout().catch(()=>false).finally(()=>{localStorage.removeItem('secretary_token');localStorage.removeItem('secretary_company_id');localStorage.removeItem('secretary_role');clearPendingLanguage();window.location.assign('/login');});}}>{tl('Sign out','Cerrar sesión')}</button>
    </header>
    <Routes>
      <Route path="/insights/secure-overview" element={canViewFinancials?<VerifiedOverview identity={identity}/>:<Navigate to={landing} replace/>}/>
      <Route path="/insights/report-studio" element={<ReportStudio key={identity??'report-pilot'}/>}/>
      <Route path="/account-security" element={<ChangePassword/>}/>
      <Route path="*" element={<Navigate to={landing} replace/>}/>
    </Routes>
  </div>;
}

/** Read mode from the server before mounting any business-data components. */
function AppAccessGate() {
  useT();
  const [mode,setMode]=useState<'checking'|'standard'|'verified_reports'|'verified_reports_only'|'unavailable'>('checking');
  const [attempt,setAttempt]=useState(0);
  useEffect(()=>{
    let active=true;
    let generation=0;
    const run=()=>{const ticket=++generation;setMode('checking');void api.get<{report_access_mode?:string}>('/auth/me').then(profile=>{
      if(active&&ticket===generation) setMode(profile.report_access_mode==='verified_reports_only'?'verified_reports_only':
        profile.report_access_mode==='standard'?'standard':
        profile.report_access_mode==='verified_reports'||profile.report_access_mode===undefined?'verified_reports':'unavailable');
    }).catch(()=>{if(active&&ticket===generation)setMode('unavailable');});};
    run();
    // Another tab changing the session requires a fresh server decision.
    const invalidate=(event:StorageEvent)=>{if(event.key==='secretary_token')run();};
    window.addEventListener('storage',invalidate);
    return ()=>{active=false;window.removeEventListener('storage',invalidate);};
  },[attempt]);
  if(mode==='checking')return <p role="status" className="p-6 text-sm">{tl('Checking reporting access…','Verificando acceso…')}</p>;
  if(mode==='unavailable')return <div className="p-6 space-y-3"><p>{tl('Access verification unavailable. No business data loaded.','No se pudo verificar el acceso. No se cargaron datos.')}</p><button type="button" className="rounded border px-3 py-2" onClick={()=>setAttempt(x=>x+1)}>{tl('Retry','Reintentar')}</button></div>;
  return mode==='verified_reports_only'?<VerifiedReportShell/>:<AppShell verifiedReports={mode==='verified_reports'}/>;
}

export function App() {
  return (
    <BrowserRouter>
      <Routes>
        {/* Public */}
        <Route path="/login"    element={<Login />} />
        <Route path="/register" element={<Register />} />
        <Route path="/accept-invite" element={<AcceptInvite />} />
        <Route path="/forgot-password" element={<ForgotPassword />} />
        <Route path="/reset-password" element={<ResetPassword />} />
        <Route path="/verify-email" element={<VerifyEmail />} />

        {/* Private — everything else goes through PrivateRoute */}
        <Route
          path="/*"
          element={
            <PrivateRoute>
              <AppAccessGate />
            </PrivateRoute>
          }
        />
      </Routes>

      <Toaster
        position="bottom-right"
        toastOptions={{ style: { fontSize: '13px', borderRadius: '10px' } }}
      />
    </BrowserRouter>
  );
}
