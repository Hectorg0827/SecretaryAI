import { version } from '../../../package.json';
import { AiMeter } from './AiMeter';
import React, { useEffect, useRef, useState } from 'react';
import { NavLink } from 'react-router-dom';
import clsx from 'clsx';
import { api, AgentStatus } from '../../lib/api';
import { useAuth, Role } from '../../hooks/useAuth';
import { useInboxStore } from '../../stores/inboxStore';
import { LionBrand } from '../lola/LionBrand';
import { LionUIIcon } from '../lola/LionUIIcon';
import './lion-sidebar.css';
import { BRAND_LABELS } from '../../lib/brand';
import { useServerModules } from '../../lib/modules';
import { useT, type TranslationKey } from '../../lib/i18n';
import { LanguageSwitcher } from '../i18n/LanguageSwitcher';
import { clearPendingLanguage } from '../../lib/i18n/sync';

const ROLE_LABELS: Record<Role, TranslationKey> = {
  owner:       'role.owner',
  manager:     'role.manager',
  sales_rep:   'role.sales_rep',
  back_office: 'role.back_office',
  viewer:      'role.viewer',
  finance_controller: 'role.finance_controller',
  ar_specialist: 'role.ar_specialist',
  ap_specialist: 'role.ap_specialist',
  pricing_billbacks: 'role.pricing_billbacks',
  warehouse: 'role.warehouse',
  compliance: 'role.compliance',
  accounting: 'role.accounting',
};

const ALL_NAV_ITEMS = [
  { to: '/',          label: BRAND_LABELS.home, labelKey: 'nav.home', icon: 'home', exact: true, roles: ['owner', 'manager', 'sales_rep', 'back_office', 'viewer', 'finance_controller', 'ar_specialist', 'ap_specialist', 'pricing_billbacks', 'warehouse', 'compliance', 'accounting'], badge: null },
  { to: '/tasks',     label: 'My Tasks', labelKey: 'nav.tasks',  icon: 'work',      exact: true,  roles: ['owner', 'manager', 'sales_rep', 'back_office', 'warehouse', 'compliance', 'accounting', 'finance_controller', 'ar_specialist', 'ap_specialist', 'pricing_billbacks'], badge: null },
  { to: '/knowledge', label: 'Company Knowledge', labelKey: 'nav.knowledge', icon: 'insights', exact: true, roles: ['owner', 'manager', 'sales_rep', 'back_office', 'warehouse', 'compliance', 'accounting', 'finance_controller', 'ar_specialist', 'ap_specialist', 'pricing_billbacks'], badge: null },
  { to: '/onboarding', label: 'Getting Started', labelKey: 'nav.onboarding', icon: 'compliance', exact: true, roles: ['owner', 'manager', 'sales_rep', 'back_office', 'warehouse', 'compliance', 'accounting', 'finance_controller', 'ar_specialist', 'ap_specialist', 'pricing_billbacks'], badge: null },
  { to: '/inbox',     label: 'Inbox', labelKey: 'nav.inbox',     icon: 'inbox',          exact: true,  roles: ['owner', 'manager', 'sales_rep', 'back_office'], badge: 'inbox'     },
  { to: '/email',     label: 'Email', labelKey: 'nav.email',     icon: 'inbox',          exact: true,  roles: ['owner', 'manager'], badge: null        },
  { to: '/work',      label: 'Work', labelKey: 'nav.work',      icon: 'work',      exact: true,  roles: ['owner', 'manager', 'sales_rep', 'back_office'], badge: null        },
  { to: '/team-link', label: 'Team Link', labelKey: 'nav.teamLink', icon: 'user', exact: false, roles: ['owner', 'manager', 'sales_rep', 'back_office', 'viewer', 'finance_controller', 'ar_specialist', 'ap_specialist', 'pricing_billbacks', 'warehouse', 'compliance', 'accounting'], badge: null },
  { to: '/dashboard', label: 'Detailed Dashboard', labelKey: 'nav.dashboard', icon: 'dashboard', exact: true, roles: ['owner', 'manager', 'sales_rep', 'back_office', 'viewer'], badge: null },
  { to: '/finance',   label: 'Finance Workspace', labelKey: 'nav.finance', icon: 'finance', exact: true, roles: ['owner', 'manager', 'finance_controller', 'ar_specialist', 'ap_specialist', 'pricing_billbacks', 'accounting'], badge: null },
  // Rep account assignment is not yet server-verified; fail closed until the
  // domain owner provides a scoped account read contract.
  { to: '/bill-backs', label: 'Bill Backs', labelKey: 'nav.billBacks', icon: 'finance', exact: true, roles: ['owner', 'manager', 'pricing_billbacks', 'finance_controller', 'ap_specialist'], badge: null },
  { to: '/accounts',  label: 'Accounts', labelKey: 'nav.accounts',  icon: 'accounts',         exact: false, roles: ['owner', 'manager', 'back_office'], badge: null        },
  { to: '/sales-desk', label: 'Sales Desk', labelKey: 'nav.salesDesk', icon: 'accounts',      exact: false, roles: ['owner', 'manager', 'sales_rep', 'back_office'], badge: null        },
  { to: '/pricing', label: 'Pricing Desk', labelKey: 'nav.pricingDesk', icon: 'finance', exact: true, roles: ['owner', 'manager', 'pricing_billbacks', 'compliance', 'finance_controller'], badge: null },
  { to: '/rate-changes', label: 'Rate Changes', labelKey: 'nav.rateChanges', icon: 'notification', exact: true, roles: ['owner', 'manager', 'pricing_billbacks', 'compliance', 'finance_controller'], badge: null },
  { to: '/inventory', label: 'Inventory', labelKey: 'nav.inventory', icon: 'inventory',       exact: false, roles: ['owner', 'manager', 'sales_rep', 'back_office', 'warehouse'], badge: null        },
  { to: '/insights',  label: 'Insights', labelKey: 'nav.insights',  icon: 'insights',     exact: false, roles: ['owner', 'manager', 'sales_rep', 'back_office', 'pricing_billbacks'], badge: null        },
  { to: '/logistics',   label: 'Logistics', labelKey: 'nav.logistics',   icon: 'logistics',     exact: false, roles: ['owner', 'manager', 'back_office', 'warehouse'],             badge: null, module: 'logistics'  },
  { to: '/compliance',  label: 'Compliance', labelKey: 'nav.compliance',  icon: 'compliance',     exact: false, roles: ['owner', 'manager', 'compliance'],                            badge: null, module: 'compliance' },
  { to: '/connectors', label: 'Connectors', labelKey: 'nav.connectors', icon: 'connectors',     exact: false, roles: ['owner', 'manager'],                            badge: null        },
  { to: '/custom-features', label: 'Custom Features', labelKey: 'nav.customFeatures', icon: 'work', exact: true, roles: ['owner', 'manager'], badge: null },
  { to: '/audit-log',  label: 'Audit Log', labelKey: 'nav.auditLog',  icon: 'audit',    exact: false, roles: ['owner', 'manager'],                            badge: null        },
  { to: '/admin',      label: 'Diagnostics', labelKey: 'nav.diagnostics', icon: 'diagnostics',  exact: false, roles: ['owner', 'manager'],                            badge: null        },
  { to: '/company-setup', label: 'Company Setup', labelKey: 'nav.companySetup', icon: 'settings', exact: true, roles: ['owner', 'manager'], badge: null },
  { to: '/settings',  label: 'Settings', labelKey: 'nav.settings',  icon: 'settings',      exact: false, roles: ['owner', 'manager'],                            badge: null        },
  { to: '/account-security', label: 'My Password', labelKey: 'nav.myPassword', icon: 'security', exact: true, roles: ['owner', 'manager', 'sales_rep', 'back_office', 'viewer', 'finance_controller', 'ar_specialist', 'ap_specialist', 'pricing_billbacks', 'warehouse', 'compliance', 'accounting'], badge: null },
] as const;

export function Sidebar({
  mobileOpen = false,
  onMobileClose = () => {},
}: {
  mobileOpen?: boolean;
  onMobileClose?: () => void;
}) {
  const { role } = useAuth();
  const { t } = useT();
  const { modules } = useServerModules();
  const [signingOut, setSigningOut] = useState(false);
  const [agent, setAgent] = useState<AgentStatus | null>(null);
  const [userName, setUserName] = useState<string | null>(null);
  const inboxUnread = useInboxStore((s) => s.unread_count);
  const inboxFilter = useInboxStore((s) => s.filter);
  // A visually offscreen drawer must also be removed from keyboard and
  // assistive-technology navigation. Desktop links remain fully accessible.
  const sidebarRef = useRef<HTMLElement>(null);
  const [isMobile, setIsMobile] = useState(
    () => typeof window !== 'undefined' && !!window.matchMedia?.('(max-width: 767px)').matches,
  );
  useEffect(() => {
    const query = window.matchMedia('(max-width: 767px)');
    const update = () => setIsMobile(query.matches);
    update();
    query.addEventListener('change', update);
    return () => query.removeEventListener('change', update);
  }, []);
  useEffect(() => {
    if (sidebarRef.current) sidebarRef.current.inert = isMobile && !mobileOpen;
  }, [isMobile, mobileOpen]);


  const logout = async () => {
    if (signingOut) return;
    setSigningOut(true);
    // Never leave someone signed in on this device because the server is slow.
    await api.auth.logout().catch(() => false);
    onMobileClose();
    localStorage.removeItem('secretary_token');
    localStorage.removeItem('secretary_company_id');
    localStorage.removeItem('secretary_role');
    clearPendingLanguage();
    window.location.href = '/login';
  };

  useEffect(() => {
    const poll = () => api.agent.status().then(setAgent).catch(() => null);
    poll();
    const t = setInterval(poll, 60_000);
    return () => clearInterval(t);
  }, []);

  useEffect(() => {
    api.get<{ name: string }>('/auth/me')
      .then((u) => setUserName(u.name))
      .catch(() => null);
  }, []);

  const connected = agent?.connected ?? false;
  const agentConfigured = Boolean(agent?.last_seen);
  // Switched-off modules (server setting) are hidden, not shown as broken links.
  const visibleItems = ALL_NAV_ITEMS.filter((item) =>
    (item.roles as readonly string[]).includes(role)
    && (!('module' in item) || modules[item.module]));

  return (
    <>
      {mobileOpen && (
        <button
          type="button"
          aria-label={t('shell.closeNavigationOverlay')}
          className="fixed inset-0 z-40 bg-slate-950/60 md:hidden"
          onClick={onMobileClose}
        />
      )}
    <aside
      ref={sidebarRef}
      id="secretaryai-sidebar"
      aria-label={t('shell.primaryNavigation')}
      role={isMobile && mobileOpen ? 'dialog' : undefined}
      aria-modal={isMobile && mobileOpen ? true : undefined}
      className={[
        'lionbi-sidebar fixed inset-y-0 left-0 z-50 flex h-dvh w-60 flex-shrink-0 flex-col bg-[#0b1122] text-white border-r border-[#2d344b]',
        'transition-transform duration-200 md:static md:h-full md:translate-x-0 md:transition-none',
        mobileOpen ? 'translate-x-0' : '-translate-x-full',
      ].join(' ')}
    >
      {/* Logo */}
      <div className="flex items-center gap-2.5 px-4 py-5 border-b border-[#30354a]">
        <button
          type="button"
          data-mobile-close="true"
          aria-label={t('shell.closeNavigation')}
          className="order-2 ml-auto rounded-md p-1 text-slate-200 focus-visible:outline-2 focus-visible:outline-white md:hidden"
          onClick={onMobileClose}
        >
          <span aria-hidden="true">×</span>
        </button>
        <div className="order-1"><LionBrand /></div>
      </div>

      {/* Navigation */}
      <nav className="min-h-0 flex-1 overflow-y-auto px-3 py-4 space-y-0.5">
        {visibleItems.map(({ to, labelKey, icon: Icon, exact, badge }) => {
          // The dashboard's email-only metric is not the unified Inbox count.
          // The Inbox API count is filtered and paginated; only expose it as a
          // badge when the unfiltered feed has actually been read successfully.
          const badgeCount = badge === 'inbox' && inboxFilter === 'all' ? inboxUnread : null;
          return (
            <NavLink
              key={to}
              to={to}
              end={exact}
              onClick={onMobileClose}
              className={({ isActive }) =>
                clsx(
                  'lionbi-navlink flex items-center gap-3 px-3 py-2.5 rounded-lg text-sm font-medium transition-colors relative',
                  isActive
                    ? 'lionbi-navlink--active bg-[#252a47] text-[#f3dca8]'
                    : 'text-[#a9b5cd] hover:text-white hover:bg-[#1c2743]',
                )
              }
            >
              <LionUIIcon kind={Icon} size={19} />
              {t(labelKey)}
              {badgeCount !== null && badgeCount > 0 && (
                <span
                  aria-label={t('nav.unreadBadge', { count: badgeCount })}
                  title={t('nav.unreadBadgeTitle')}
                  className="ml-auto bg-red-500 text-white text-[10px] font-bold px-1.5 py-0.5 rounded-full min-w-[18px] text-center leading-none"
                >
                  {badgeCount > 99 ? '99+' : badgeCount}
                </span>
              )}
            </NavLink>
          );
        })}
      </nav>

      {/* Footer */}
      <div className="px-4 py-4 border-t border-slate-800 space-y-2">
        {/* User badge */}
        <div className="flex items-center gap-2 px-3 py-2 rounded-lg bg-slate-800/60">
          <LionUIIcon kind="user" size={14} className="text-slate-400 flex-shrink-0" />
          <div className="min-w-0">
            {userName && (
              <div className="text-xs font-medium text-slate-200 truncate">{userName}</div>
            )}
            <div className="text-[10px] text-slate-300 capitalize">{t(ROLE_LABELS[role])}</div>
          </div>
        </div>

        <AiMeter />

        {/* Agent status */}
        <div className={clsx(
          'flex items-center gap-2 text-xs px-3 py-2 rounded-lg',
          connected ? 'bg-emerald-900/40 text-emerald-400' : 'bg-slate-800 text-slate-300',
        )}>
          {connected ? <LionUIIcon kind="online" size={12} /> : <LionUIIcon kind="offline" size={12} />}
          <span>{connected ? t('sidebar.agentOnline') : agentConfigured ? t('sidebar.agentOffline') : t('sidebar.agentNotConfigured')}</span>
          {connected && (
            <span className="ml-auto w-1.5 h-1.5 rounded-full bg-emerald-400 animate-pulse" />
          )}
        </div>

        <LanguageSwitcher className="mx-1" />
        <button
          onClick={() => { void logout(); }}
          disabled={signingOut}
          className="flex items-center gap-2 w-full px-3 py-2 rounded-lg text-xs text-slate-300 hover:text-red-400 hover:bg-slate-800/60 transition-colors"
        >
          <LionUIIcon kind="logout" size={12} />
          {t('sidebar.signOut')}
        </button>
        <div className="text-[10px] text-slate-300 px-1">v{version}</div>
      </div>
    </aside>
    </>
  );
}
