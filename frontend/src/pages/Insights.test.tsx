import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { api } from '../lib/api';
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { Insights } from './Insights';
import { INSIGHTS, insightsForRole } from './insights/registry';
import type { Role } from '../hooks/useAuth';

// Roles the /insights route admits (App.tsx RoleGuard).
const ROUTE_ROLES: readonly Role[] = ['owner', 'manager', 'sales_rep', 'back_office', 'pricing_billbacks'];

let root: Root | undefined;
let container: HTMLDivElement | undefined;

function setTestRole(role: string) {
  const payload = btoa(JSON.stringify({ sub: 'u1', company_id: 'c1', role }));
  localStorage.setItem('secretary_token', 'header.' + payload + '.signature');
}

async function render(path: string, verified = false) {
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => {
    root?.render(
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/insights" element={<Insights verified={verified} />} />
          <Route path="/insights/:slug" element={<Insights verified={verified} />} />
        </Routes>
      </MemoryRouter>,
    );
  });
  return container;
}

beforeEach(() => { vi.spyOn(api, 'get').mockRejectedValue(new Error('Source not configured in registry test')); });
afterEach(async () => {
  vi.restoreAllMocks();
  if (root) await act(async () => root?.unmount());
  root = undefined;
  container?.remove();
  container = undefined;
  localStorage.clear();
});

describe('insight registry contract', () => {
  it('gives every module a unique URL-safe slug', () => {
    const slugs = INSIGHTS.map((mod) => mod.meta.slug);
    expect(new Set(slugs).size).toBe(slugs.length);
    for (const slug of slugs) expect(slug).toMatch(/^[a-z0-9]+(-[a-z0-9]+)*$/);
  });

  it('only offers modules to roles the insights route admits', () => {
    for (const mod of INSIGHTS) {
      expect(mod.meta.roles.length, mod.meta.slug).toBeGreaterThan(0);
      for (const role of mod.meta.roles) expect(ROUTE_ROLES, mod.meta.slug).toContain(role);
      expect(mod.meta.title.trim(), mod.meta.slug).not.toBe('');
      expect(mod.meta.description.trim(), mod.meta.slug).not.toBe('');
    }
  });
});

describe('insights page', () => {
  it.each(ROUTE_ROLES)('lists exactly the modules allowed for %s', async (role) => {
    setTestRole(role);
    const page = await render('/insights');
    const links = [...page.querySelectorAll('a[href^="/insights/"]')].map((a) => a.getAttribute('href'));
    expect(links.sort()).toEqual(insightsForRole(role).map((mod) => `/insights/${mod.meta.slug}`).sort());
    expect(page.textContent).toContain('nothing here sends, orders or changes anything');
  });

  it('provides a labelled keyboard-focusable scrolling region for the report library', async () => {
    setTestRole('owner');
    const page = await render('/insights');
    const library = page.querySelector<HTMLElement>('[role="region"][aria-labelledby="report-library-heading"]');
    expect(library).not.toBeNull();
    expect(library?.tabIndex).toBe(0);
    expect(library?.classList.contains('h-full')).toBe(true);
    expect(library?.classList.contains('overflow-y-auto')).toBe(true);
    expect(library?.querySelector('#report-library-heading')?.textContent?.trim()).toBe('Report library');
  });

  it('searches only permitted reports, then restores them when cleared', async () => {
    setTestRole('owner');
    const page = await render('/insights');
    const input = page.querySelector<HTMLInputElement>('input[type="search"]')!;
    const permitted = insightsForRole('owner');
    expect(permitted.length).toBeGreaterThan(0);
    const change = async (value: string) => {
      await act(async () => {
        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, value);
        input.dispatchEvent(new Event('input', { bubbles: true }));
      });
    };
    await change('no-match-for-this-report-98765');
    expect(page.querySelectorAll('a[href^="/insights/"]')).toHaveLength(0);
    await change('');
    expect(page.querySelectorAll('a[href^="/insights/"]')).toHaveLength(permitted.length);
    const select = page.querySelector('select')!;
    await act(async () => {
      select.value = permitted[0].meta.group;
      select.dispatchEvent(new Event('change', { bubbles: true }));
    });
    expect([...page.querySelectorAll('a[href^="/insights/"]')].map((a) => a.getAttribute('href')).sort())
      .toEqual(permitted.filter((m) => m.meta.group === select.value).map((m) => '/insights/' + m.meta.slug).sort());
  });

  it('refuses an unknown or disallowed insight instead of rendering it', async () => {
    setTestRole('owner');
    const page = await render('/insights/not-a-real-insight');
    expect(page.textContent).toContain('This insight is not available for your role.');
  });

  it('does not render a module to a role outside its list', async () => {
    const restricted = INSIGHTS.find((mod) => ROUTE_ROLES.some((role) => !mod.meta.roles.includes(role)));
    if (!restricted) return;
    const outsider = ROUTE_ROLES.find((role) => !restricted.meta.roles.includes(role))!;
    setTestRole(outsider);
    const page = await render(`/insights/${restricted.meta.slug}`);
    expect(page.textContent).toContain('This insight is not available for your role.');
  });
});

describe('verified reporting in the normal shell', () => {
  it('never falls back to company-wide summaries when verification fails', async () => {
    setTestRole('owner');
    const page = await render('/insights', true);
    expect(page.textContent).toContain('Sales or access could not be verified');
    const region = page.querySelector<HTMLElement>('[role="region"][aria-label="Verified reports"]');
    expect(region?.classList.contains('overflow-y-auto')).toBe(true);
    expect(region?.tabIndex).toBe(0);
    expect(page.querySelector('#report-library-heading')).toBeNull();
    expect(vi.mocked(api.get).mock.calls.map(call => call[0])).toEqual(['/api/report-studio/overview']);
  });

  it.each(['/insights/sales-report', '/insights/receivables', '/insights/my-reports', '/insights/goals-and-watch'])(
    'opens the current catalog for a legacy bookmark %s', async path => {
      setTestRole('manager');
      const page = await render(path, true);
      expect(page.textContent).toContain('Report Studio');
      expect(vi.mocked(api.get).mock.calls.map(call => call[0])).toEqual(['/api/report-studio/catalog']);
    });

  it('opens only the scoped catalog for a sales rep', async () => {
    setTestRole('sales_rep');
    await render('/insights', true);
    expect(vi.mocked(api.get).mock.calls.map(call => call[0])).toEqual(['/api/report-studio/catalog']);
  });
});

