import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { ROLE_PERMISSIONS, type Role } from '../hooks/useAuth';
import { areasForRole, findPage, NAV_AREAS, switchedOffPages } from './navigation';
import { MODULES_OFF } from './modules';

const ALL_ON = { logistics: true, compliance: true, computer_use: true };
const ROLES = Object.keys(ROLE_PERMISSIONS) as Role[];
const app = readFileSync(resolve(process.cwd(), 'src/App.tsx'), 'utf8');
const shell = app.slice(app.indexOf('<main'), app.indexOf('</main>'));

/** Each signed-in route with the roles its guard allows (all roles if unguarded). */
const routes = new Map<string, string[]>();
for (const block of shell.split(/<Route\b/).slice(1)) {
  const path = block.match(/path="([^"]+)"/)?.[1];
  if (!path || block.includes('<Navigate') || path === '/tools') continue;
  const guard = block.match(/RoleGuard roles=\{\[([^\]]+)\]/)?.[1];
  routes.set(path, guard ? [...guard.matchAll(/'(\w+)'/g)].map((m) => m[1]).sort() : [...ROLES].sort());
}
// These two paths are built from a list in App.tsx.
routes.set('/insights', [...shell.slice(shell.indexOf("['/insights'")).match(/RoleGuard roles=\{\[([^\]]+)\]/)![1]
  .matchAll(/'(\w+)'/g)].map((m) => m[1]).sort());

const pages = NAV_AREAS.flatMap((area) => area.pages);

describe('navigation list', () => {
  it('has a way in to every screen in the app, and nothing that does not exist', () => {
    expect(pages.map((page) => page.to).sort()).toEqual([...routes.keys()].sort());
  });

  it.each(pages.map((page) => [page.to, page] as const))('%s is offered to exactly the roles its guard allows', (to, page) => {
    // The dashboard route has no role guard; the menu offers it only where the server returns data.
    const allowed = routes.get(to)!;
    if (to === '/dashboard') {
      expect(allowed).toEqual(expect.arrayContaining([...page.roles]));
      return;
    }
    expect([...page.roles].sort()).toEqual(allowed);
  });

  it('keeps every role to seven areas plus settings', () => {
    for (const role of ROLES) {
      expect(areasForRole(role, ALL_ON).filter((area) => area.id !== 'settings').length).toBeLessThanOrEqual(7);
    }
  });

  it('reports switched-off screens only to roles that would have them', () => {
    expect(switchedOffPages('owner', MODULES_OFF).map((page) => page.to)).toEqual(['/logistics', '/compliance']);
    expect(switchedOffPages('sales_rep', MODULES_OFF)).toEqual([]);
    expect(switchedOffPages('owner', ALL_ON)).toEqual([]);
  });

  it('opens the command center first without granting any new report route', () => {
    for (const role of ROLES) {
      const pages = areasForRole(role, ALL_ON).find((area) => area.id === 'reports')?.pages ?? [];
      const expected: string[] = [];
      if (['owner', 'manager', 'sales_rep', 'back_office', 'viewer'].includes(role)) expected.push('/dashboard');
      if (['owner', 'manager', 'sales_rep', 'back_office', 'pricing_billbacks'].includes(role)) expected.push('/insights');
      expected.push('/report-studio'); // opens for everyone; the server shows only what the owner allowed
      expect(pages.map((page) => page.to)).toEqual(expected);
    }
  });

  it('matches nested paths to the right screen', () => {
    const at = (path: string) => findPage(NAV_AREAS, path)?.page.to;
    expect(at('/')).toBe('/');
    expect(at('/finance/planning')).toBe('/finance/planning');
    expect(at('/insights/some-report')).toBe('/insights');
    expect(at('/tools')).toBeUndefined();
  });
});
