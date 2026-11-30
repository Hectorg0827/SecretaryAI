/** UI navigation guards: backend RBAC and JWT signature checks remain authoritative. */
import type { ReactNode } from 'react';
import { Navigate, useLocation } from 'react-router-dom';
import { useAuth, type Role } from '../../hooks/useAuth';
import { useServerModules, type ServerModule } from '../../lib/modules';

/** Redirect unauthenticated browser navigation to login. */
export function PrivateRoute({ children }: { children: ReactNode }) {
  const location = useLocation();
  if (!localStorage.getItem('secretary_token')) {
    return <Navigate to="/login" state={{ from: location }} replace />;
  }
  return <>{children}</>;
}

/** Role-specific UI navigation. API permissions are checked separately. */
export function RoleGuard({ roles, children }: { roles: Role[]; children: ReactNode }) {
  const { role } = useAuth();
  if (!roles.includes(role)) {
    return <Navigate to="/" replace />;
  }
  return <>{children}</>;
}

/**
 * Send navigation away from a module the server has switched off (for example
 * an old bookmark). The API refuses the module's requests regardless.
 */
export function ModuleGuard({ module, children }: { module: ServerModule; children: ReactNode }) {
  const { modules, loaded } = useServerModules();
  if (!loaded) {
    return <p role="status" className="p-6 text-sm text-slate-500">Loading…</p>;
  }
  if (!modules[module]) {
    return <Navigate to="/" replace />;
  }
  return <>{children}</>;
}
