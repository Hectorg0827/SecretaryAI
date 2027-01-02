import { Suspense, lazy, useEffect, useRef, useState } from 'react';
import { LionUIIcon } from './components/lola/LionUIIcon';
import './lion-workspace.css';
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { Toaster } from 'react-hot-toast';
import { Sidebar } from './components/layout/Sidebar';
import { LionBrand } from './components/lola/LionBrand';
import { AutomationPausedIndicator } from './components/safety/AutomationPausedIndicator';
import { AccountNotices } from './components/layout/AccountNotices';
import { DigPanel } from './components/dig/DigPanel';
import { MoneyPanel } from './components/dig/MoneyPanel';
import { LolaFloatingAssistant } from './components/layout/LolaFloatingAssistant';
import { RepNav } from './components/layout/RepNav';
import { AreaTabs } from './components/layout/AreaTabs';
import { LolaHome } from './pages/LolaHome';
import { Login } from './pages/Login';
import { Register } from './pages/Register';
import { AcceptInvite } from './pages/AcceptInvite';
import { ChangePassword, ForgotPassword, ResetPassword, VerifyEmail } from './pages/PasswordSecurity';
import { ModuleGuard, PrivateRoute, RoleGuard } from './components/auth/RouteGuards';
import { useT } from './lib/i18n';
import { syncLanguageWithServer } from './lib/i18n/sync';

// Lazy-load operational workspaces so Login and Lola Home open without downloading all 26 modules upfront.
const AllTools = lazy(() => import('./pages/AllTools').then((m) => ({ default: m.AllTools })));
const Dashboard = lazy(() => import('./pages/Dashboard').then((m) => ({ default: m.Dashboard })));
const Accounts = lazy(() => import('./pages/Accounts').then((m) => ({ default: m.Accounts })));
const Inventory = lazy(() => import('./pages/Inventory').then((m) => ({ default: m.Inventory })));
const Settings = lazy(() => import('./pages/Settings').then((m) => ({ default: m.Settings })));
const Inbox = lazy(() => import('./pages/Inbox'));
const EmailInbox = lazy(() => import('./pages/EmailInbox'));
const Work = lazy(() => import('./pages/Work'));
const Logistics = lazy(() => import('./pages/Logistics').then((m) => ({ default: m.Logistics })));
const Compliance = lazy(() => import('./pages/Compliance').then((m) => ({ default: m.Compliance })));
const Connectors = lazy(() => import('./pages/Connectors').then((m) => ({ default: m.Connectors })));
const AuditLog = lazy(() => import('./pages/AuditLog').then((m) => ({ default: m.AuditLog })));
const AdminDiag = lazy(() => import('./pages/AdminDiag').then((m) => ({ default: m.AdminDiag })));
const Insights = lazy(() => import('./pages/Insights').then((m) => ({ default: m.Insights })));
const FinanceWorkspace = lazy(() => import('./pages/FinanceWorkspace').then((m) => ({ default: m.FinanceWorkspace })));
const Tasks = lazy(() => import('./pages/Tasks').then((m) => ({ default: m.Tasks })));
const Knowledge = lazy(() => import('./pages/Knowledge').then((m) => ({ default: m.Knowledge })));
const OnboardingPage = lazy(() => import('./pages/OnboardingPage').then((m) => ({ default: m.OnboardingPage })));
const FinancePlanning = lazy(() => import('./pages/FinancePlanning').then((m) => ({ default: m.FinancePlanning })));
const SupplierOrders = lazy(() => import('./pages/SupplierOrders').then((m) => ({ default: m.SupplierOrders })));
const BillBacks = lazy(() => import('./pages/BillBacks').then((m) => ({ default: m.BillBacks })));
const CustomFeatures = lazy(() => import('./pages/CustomFeatures').then((m) => ({ default: m.CustomFeatures })));
const TeamLink = lazy(() => import('./pages/TeamLink').then((m) => ({ default: m.TeamLink })));
const ReportStudio = lazy(() => import('./pages/ReportStudio').then((m) => ({ default: m.ReportStudio })));
const SalesDesk = lazy(() => import('./pages/SalesDesk').then((m) => ({ default: m.SalesDesk })));
const PricingDesk = lazy(() => import('./pages/PricingDesk').then((m) => ({ default: m.PricingDesk })));
const RateChanges = lazy(() => import('./pages/RateChanges').then((m) => ({ default: m.RateChanges })));
const PlanDay = lazy(() => import('./pages/PlanDay').then((m) => ({ default: m.PlanDay })));
const CompanySetup = lazy(() => import('./pages/CompanySetup').then((m) => ({ default: m.CompanySetup })));

function RoleHome() {
  // The new Lion BI entry point is Lola. Sensitive data remains guarded by
  // the existing backend scopes; legacy operational screens are untouched.
  return <LolaHome />;
}

/** Shell with sidebar + main area — only shown for authenticated routes. */
function AppShell() {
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
        <Suspense fallback={<div className="p-6 text-sm text-slate-400" role="status" aria-live="polite">Loading…</div>}>
        <Routes>
          <Route path="/" element={<RoleHome />} />
          {/* Lists only what the signed-in role may open. */}
          <Route path="/tools" element={<AllTools />} />
          <Route path="/dashboard" element={<Dashboard />} />
          <Route path="/report-studio" element={<ReportStudio />} />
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
          <Route path="/supplier-orders" element={<RoleGuard roles={['owner', 'manager']}><SupplierOrders /></RoleGuard>} />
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
          <Route path="/plan-day" element={<RoleGuard roles={['sales_rep']}><PlanDay /></RoleGuard>} />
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
                  <Insights />
                </RoleGuard>
              }
            />
          ))}
          {/* Catch-all → dashboard */}
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
        </Suspense>
        </div>
        <RepNav />
      </main>
      <LolaFloatingAssistant />
      <DigPanel />
      <MoneyPanel />
    </div>
  );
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
              <AppShell />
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
