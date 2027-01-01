import { clearDeviceCopy } from '../../lib/deviceCopy';
import { version } from '../../../package.json';
import { AiMeter } from './AiMeter';
import React, { useEffect, useRef, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import clsx from 'clsx';
import { api, AgentStatus } from '../../lib/api';
import { useAuth, Role } from '../../hooks/useAuth';
import { useInboxStore } from '../../stores/inboxStore';
import { LionBrand } from '../lola/LionBrand';
import { LionUIIcon, type LionUIIconKind } from '../lola/LionUIIcon';
import './lion-sidebar.css';
import { areaLabelKey, areasForRole, findPage } from '../../lib/navigation';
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
    clearDeviceCopy();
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
  const areas = areasForRole(role, modules);
  const { pathname } = useLocation();
  const activeArea = findPage(areas, pathname)?.area.id;
  const mainAreas = areas.filter((area) => area.id !== 'settings');
  const settingsArea = areas.find((area) => area.id === 'settings');
  // The Inbox API count is filtered and paginated; only expose it as a badge
  // when the unfiltered feed has actually been read successfully.
  const inboxBadge = inboxFilter === 'all' ? inboxUnread : null;

  const link = (to: string, label: string, icon: LionUIIconKind, active: boolean, badge: number | null = null) => (
    <Link key={to} to={to} onClick={onMobileClose} aria-current={active ? 'page' : undefined}
      className={clsx('lionbi-navlink', active && 'lionbi-navlink--active')}>
      <LionUIIcon kind={icon} size={18} />
      {label}
      {badge !== null && badge > 0 && (
        <span aria-label={t('nav.unreadBadge', { count: badge })} title={t('nav.unreadBadgeTitle')}
          className="ml-auto min-w-5 rounded-full bg-accent px-1.5 py-0.5 text-center text-[11px] font-semibold leading-none text-white">
          {badge > 99 ? '99+' : badge}
        </span>
      )}
    </Link>
  );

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
        'lionbi-sidebar fixed inset-y-0 left-0 z-50 flex h-dvh w-60 flex-shrink-0 flex-col border-r border-line bg-canvas text-ink',
        'transition-transform duration-200 md:static md:h-full md:translate-x-0 md:transition-none',
        mobileOpen ? 'translate-x-0' : '-translate-x-full',
      ].join(' ')}
    >
      {/* Logo */}
      <div className="flex items-center gap-2.5 px-4 pb-4 pt-5">
        <button
          type="button"
          data-mobile-close="true"
          aria-label={t('shell.closeNavigation')}
          className="order-2 ml-auto rounded-md h-9 w-9 text-xl text-muted hover:bg-hover md:hidden"
          onClick={onMobileClose}
        >
          <span aria-hidden="true">×</span>
        </button>
        <div className="order-1 min-w-0 flex-1"><LionBrand /></div>
      </div>

      {/* Navigation: main areas first; every other screen is a tab or in All tools. */}
      <nav className="min-h-0 flex-1 space-y-0.5 overflow-y-auto px-3 py-2">
        {mainAreas.map((area) => link(area.pages[0].to, t(areaLabelKey(area)), area.icon, area.id === activeArea,
          area.pages.some((page) => page.to === '/inbox') ? inboxBadge : null))}
      </nav>

      <div className="space-y-0.5 px-3 pb-3">
        {link('/tools', t('nav.allTools'), 'search', pathname === '/tools')}
        {settingsArea && link(settingsArea.pages[0].to, t(areaLabelKey(settingsArea)), 'settings', activeArea === 'settings')}
      </div>

      <div className="space-y-2 border-t border-line px-3 py-3">
        <AiMeter />
        {/* Everything about "me on this device" folds away under the person's name. */}
        <details className="lionbi-account">
          <summary>
            <LionUIIcon kind="user" size={18} />
            <span className="min-w-0 flex-1">
              {userName && <span className="block truncate text-[13px] font-medium text-ink">{userName}</span>}
              <span className="block text-xs text-muted">{t(ROLE_LABELS[role])}</span>
            </span>
            <LionUIIcon kind="chevron" size={14} className="lionbi-account__chevron" />
          </summary>
          <div className="space-y-2 px-3 pb-1 pt-2">
            <LanguageSwitcher />
            <div className={clsx('flex items-center gap-2 text-xs', connected ? 'text-emerald-700' : 'text-muted')}>
              <LionUIIcon kind={connected ? 'online' : 'offline'} size={14} />
              <span>{connected ? t('sidebar.agentOnline') : agentConfigured ? t('sidebar.agentOffline') : t('sidebar.agentNotConfigured')}</span>
            </div>
            <button type="button" onClick={() => { void logout(); }} disabled={signingOut}
              className="flex min-h-8 items-center gap-2 text-[13px] font-medium text-ink hover:text-red-700">
              <LionUIIcon kind="logout" size={14} />
              {t('sidebar.signOut')}
            </button>
            <div className="text-[11px] text-muted">v{version}</div>
          </div>
        </details>
      </div>
    </aside>
    </>
  );
}
