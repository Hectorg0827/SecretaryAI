/**
 * useAuth — central role/permission hook.
 *
 * Reads the role from the JWT payload (not localStorage) so it cannot be
 * tampered with via DevTools. The JWT is signed by the backend; modifying
 * the payload would invalidate the signature and all API calls would 403.
 *
 * Exposes:
 *   · role           — the raw role string, sourced from JWT
 *   · hasPermission  — checks the ROLE_PERMISSIONS map (mirrors backend rbac.py)
 *   · helper booleans for the most common UI gates
 */

export type Role = 'owner' | 'manager' | 'sales_rep' | 'back_office' | 'viewer'
  | 'finance_controller' | 'ar_specialist' | 'ap_specialist' | 'pricing_billbacks'
  | 'warehouse' | 'compliance' | 'accounting';

// Mirrors backend/app/auth/rbac.py ROLE_PERMISSIONS exactly
export const ROLE_PERMISSIONS: Record<Role, Set<string>> = {
  owner: new Set([
    'view_all', 'manage_users', 'approve_actions', 'manage_billing',
    'view_financials', 'trigger_actions', 'run_reports', 'draft_purchase_orders',
    'view_inventory', 'view_orders', 'view_customers', 'view_own_accounts',
    'view_dashboard', 'manage_inventory', 'view_finance_workspace', 'view_pricing',
    'use_team_workspace', 'manage_team_tasks', 'manage_knowledge',
    'manage_compliance', 'enter_orders',
  ]),
  manager: new Set([
    'view_all', 'approve_actions', 'trigger_actions', 'view_financials',
    'run_reports', 'draft_purchase_orders',
    'view_inventory', 'view_orders', 'view_customers', 'view_own_accounts',
    'view_dashboard', 'manage_inventory', 'view_finance_workspace', 'view_pricing',
    'use_team_workspace', 'manage_team_tasks', 'manage_knowledge',
    'manage_compliance', 'enter_orders',
  ]),
  sales_rep: new Set([
    'view_own_accounts', 'view_inventory', 'use_team_workspace',
  ]),
  back_office: new Set([
    'view_inventory', 'view_orders', 'run_reports', 'view_customers',
    'draft_purchase_orders', 'use_team_workspace', 'enter_orders',
  ]),
  viewer: new Set([
    'view_dashboard',
  ]),
  finance_controller: new Set(['view_finance_workspace', 'use_team_workspace']),
  ar_specialist: new Set(['view_finance_workspace', 'use_team_workspace']),
  ap_specialist: new Set(['view_finance_workspace', 'use_team_workspace']),
  pricing_billbacks: new Set(['view_finance_workspace', 'view_pricing', 'use_team_workspace']),
  warehouse: new Set(['view_inventory', 'view_orders', 'use_team_workspace']),
  compliance: new Set(['view_compliance_calendar', 'manage_compliance', 'use_team_workspace']),
  accounting: new Set(['view_finance_workspace', 'use_team_workspace']),
};

/**
 * Decode the JWT payload section (base64url → JSON) and return the role claim.
 * No crypto needed on the client — the backend verifies the signature on every
 * API call. We only read the claim for UI gating.
 */
function parseJwtRole(token: string): string {
  try {
    const base64url = token.split('.')[1];
    // base64url → base64: replace - with + and _ with /
    const base64 = base64url.replace(/-/g, '+').replace(/_/g, '/');
    const payload = JSON.parse(atob(base64));
    return typeof payload.role === 'string' ? payload.role : 'viewer';
  } catch {
    return 'viewer';
  }
}

export function useAuth() {
  // Source of truth: the signed JWT token — not the writable localStorage.secretary_role
  const token = localStorage.getItem('secretary_token') ?? '';
  const raw   = token ? parseJwtRole(token) : 'viewer';
  const role  = (Object.keys(ROLE_PERMISSIONS).includes(raw) ? raw : 'viewer') as Role;

  function hasPermission(permission: string): boolean {
    const perms = ROLE_PERMISSIONS[role];
    // Match the server's exact RBAC check. "view_all" is a read scope,
    // never permission to administer billing, users or credentials.
    return perms.has(permission);
  }

  return {
    role,
    hasPermission,
    // Convenience booleans used across components
    canApprove:         hasPermission('approve_actions'),
    canViewFinancials:  hasPermission('view_financials'),
    canDraftPO:         hasPermission('view_inventory') && hasPermission('trigger_actions')
                          || role === 'back_office',
    canTriggerActions:  hasPermission('trigger_actions'),
    canAccessChat:      role === 'owner' || role === 'manager' || role === 'sales_rep',
    canAccessSettings:  hasPermission('manage_billing') || role === 'manager',
    canAccessAccounts:  hasPermission('view_all') || hasPermission('view_own_accounts') || hasPermission('view_customers'),
    canAccessInventory: hasPermission('view_inventory') || hasPermission('view_all'),
  };
}
