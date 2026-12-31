/**
 * The one list of screens behind the menu, the tabs inside each area and the
 * All tools page. Hiding a link is a convenience, never a permission: the route
 * guards in App.tsx and the server decide what a role may open.
 * navigation.test.ts fails if a screen in App.tsx is missing here or if the
 * roles drift apart.
 */
import type { Role } from '../hooks/useAuth';
import type { LionUIIconKind } from '../components/lola/LionUIIcon';
import { BRAND_LABELS } from './brand';
import type { TranslationKey } from './i18n';
import type { ServerModule, ServerModules } from './modules';

export type AreaId = 'home' | 'sales' | 'finance' | 'operations' | 'reports' | 'actions' | 'team' | 'settings';

export interface NavPage {
  to: string;
  labelKey: TranslationKey;
  descriptionKey: TranslationKey;
  roles: readonly Role[];
  module?: ServerModule;
}

export interface NavArea {
  id: AreaId;
  label?: string;
  labelKey: TranslationKey;
  icon: LionUIIconKind;
  pages: readonly NavPage[];
}

const ADMINS: readonly Role[] = ['owner', 'manager'];
const EVERYONE: readonly Role[] = ['owner', 'manager', 'sales_rep', 'back_office', 'viewer', 'finance_controller',
  'ar_specialist', 'ap_specialist', 'pricing_billbacks', 'warehouse', 'compliance', 'accounting'];
const STAFF = EVERYONE.filter((role) => role !== 'viewer');
const DESK: readonly Role[] = ['owner', 'manager', 'sales_rep', 'back_office'];
const PLANNING: readonly Role[] = ['owner', 'manager', 'finance_controller', 'ar_specialist', 'ap_specialist', 'pricing_billbacks'];
const PRICING: readonly Role[] = ['owner', 'manager', 'pricing_billbacks', 'compliance', 'finance_controller'];

export const NAV_AREAS: readonly NavArea[] = [
  { id: 'home', label: BRAND_LABELS.home, labelKey: 'nav.home', icon: 'home', pages: [
    { to: '/', labelKey: 'nav.home', descriptionKey: 'tool.home', roles: EVERYONE },
  ] },
  { id: 'sales', labelKey: 'area.sales', icon: 'accounts', pages: [
    { to: '/plan-day', labelKey: 'nav.planDay', descriptionKey: 'tool.planDay', roles: ['sales_rep'] },
    { to: '/sales-desk', labelKey: 'nav.salesDesk', descriptionKey: 'tool.salesDesk', roles: DESK },
    { to: '/accounts', labelKey: 'nav.accounts', descriptionKey: 'tool.accounts', roles: ['owner', 'manager', 'back_office'] },
    { to: '/pricing', labelKey: 'nav.pricingDesk', descriptionKey: 'tool.pricingDesk', roles: PRICING },
    { to: '/rate-changes', labelKey: 'nav.rateChanges', descriptionKey: 'tool.rateChanges', roles: PRICING },
  ] },
  { id: 'finance', labelKey: 'area.finance', icon: 'finance', pages: [
    { to: '/finance', labelKey: 'nav.finance', descriptionKey: 'tool.finance', roles: [...PLANNING, 'accounting'] },
    { to: '/finance/planning', labelKey: 'nav.financePlanning', descriptionKey: 'tool.financePlanning', roles: PLANNING },
    { to: '/bill-backs', labelKey: 'nav.billBacks', descriptionKey: 'tool.billBacks', roles: ['owner', 'manager', 'pricing_billbacks', 'finance_controller', 'ap_specialist'] },
  ] },
  { id: 'operations', labelKey: 'area.operations', icon: 'inventory', pages: [
    { to: '/inventory', labelKey: 'nav.inventory', descriptionKey: 'tool.inventory', roles: [...DESK, 'warehouse'] },
    { to: '/supplier-orders', labelKey: 'nav.supplierOrders', descriptionKey: 'tool.supplierOrders', roles: ADMINS },
    { to: '/logistics', labelKey: 'nav.logistics', descriptionKey: 'tool.logistics', roles: ['owner', 'manager', 'back_office', 'warehouse'], module: 'logistics' },
    { to: '/compliance', labelKey: 'nav.compliance', descriptionKey: 'tool.compliance', roles: ['owner', 'manager', 'compliance'], module: 'compliance' },
  ] },
  { id: 'reports', labelKey: 'area.reports', icon: 'insights', pages: [
    { to: '/dashboard', labelKey: 'nav.dashboard', descriptionKey: 'tool.dashboard', roles: [...DESK, 'viewer'] },
    { to: '/insights', labelKey: 'nav.insights', descriptionKey: 'tool.insights', roles: [...DESK, 'pricing_billbacks'] },
    // Everyone: the owner decides person by person what is inside.
    { to: '/report-studio', labelKey: 'nav.reportStudio', descriptionKey: 'tool.reportStudio', roles: EVERYONE },
  ] },
  { id: 'actions', labelKey: 'area.actions', icon: 'work', pages: [
    { to: '/inbox', labelKey: 'nav.inbox', descriptionKey: 'tool.inbox', roles: DESK },
    { to: '/tasks', labelKey: 'nav.tasks', descriptionKey: 'tool.tasks', roles: STAFF },
    { to: '/email', labelKey: 'nav.email', descriptionKey: 'tool.email', roles: ADMINS },
    { to: '/work', labelKey: 'nav.work', descriptionKey: 'tool.work', roles: DESK },
  ] },
  { id: 'team', labelKey: 'area.team', icon: 'user', pages: [
    { to: '/team-link', labelKey: 'nav.teamLink', descriptionKey: 'tool.teamLink', roles: EVERYONE },
    { to: '/knowledge', labelKey: 'nav.knowledge', descriptionKey: 'tool.knowledge', roles: STAFF },
    { to: '/onboarding', labelKey: 'nav.onboarding', descriptionKey: 'tool.onboarding', roles: STAFF },
  ] },
  { id: 'settings', labelKey: 'nav.settings', icon: 'settings', pages: [
    { to: '/settings', labelKey: 'area.general', descriptionKey: 'tool.settings', roles: ADMINS },
    { to: '/company-setup', labelKey: 'nav.companySetup', descriptionKey: 'tool.companySetup', roles: ADMINS },
    { to: '/connectors', labelKey: 'nav.connectors', descriptionKey: 'tool.connectors', roles: ADMINS },
    { to: '/custom-features', labelKey: 'nav.customFeatures', descriptionKey: 'tool.customFeatures', roles: ADMINS },
    { to: '/audit-log', labelKey: 'nav.auditLog', descriptionKey: 'tool.auditLog', roles: ADMINS },
    { to: '/admin', labelKey: 'nav.diagnostics', descriptionKey: 'tool.diagnostics', roles: ADMINS },
    { to: '/account-security', labelKey: 'nav.myPassword', descriptionKey: 'tool.myPassword', roles: EVERYONE },
  ] },
];

/** Areas and screens this role can open now. Switched-off modules are left out. */
export function areasForRole(role: Role, modules: ServerModules): NavArea[] {
  return NAV_AREAS
    .map((area) => ({
      ...area,
      pages: area.pages.filter((page) => page.roles.includes(role) && (!page.module || modules[page.module])),
    }))
    .filter((area) => area.pages.length > 0);
}

/** Screens the role would have if the company switched the module on. */
export function switchedOffPages(role: Role, modules: ServerModules): NavPage[] {
  return NAV_AREAS.flatMap((area) => area.pages)
    .filter((page) => page.module && !modules[page.module] && page.roles.includes(role));
}

/** Longest match wins, so /finance/planning is not mistaken for /finance. */
export function findPage(areas: readonly NavArea[], pathname: string): { area: NavArea; page: NavPage } | null {
  let best: { area: NavArea; page: NavPage } | null = null;
  for (const area of areas) {
    for (const page of area.pages) {
      const hit = pathname === page.to || (page.to !== '/' && pathname.startsWith(`${page.to}/`));
      if (hit && (!best || page.to.length > best.page.to.length)) best = { area, page };
    }
  }
  return best;
}

/** An area with a single screen is named after that screen, so the menu never surprises. */
export function areaLabelKey(area: NavArea): TranslationKey {
  return area.pages.length === 1 ? area.pages[0].labelKey : area.labelKey;
}
