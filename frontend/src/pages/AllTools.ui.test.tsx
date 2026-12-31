import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({ role: 'owner', get: vi.fn() }));
vi.mock('../hooks/useAuth', () => ({ useAuth: () => ({ role: mocks.role }) }));
vi.mock('../lib/api', () => ({ api: { get: mocks.get } }));
vi.mock('./insights/registry', () => ({
  insightsForRole: (role: string) => (role === 'warehouse' ? [] : [
    { meta: { slug: 'money-owed', title: 'Money owed to you', description: 'Unpaid invoices.' } },
  ]),
}));

import { resetServerModulesCache } from '../lib/modules';
import { useLanguageStore } from '../lib/i18n';
import { AllTools } from './AllTools';

let root: Root;
let node: HTMLDivElement;

async function show() {
  node = document.createElement('div');
  document.body.appendChild(node);
  root = createRoot(node);
  await act(async () => { root.render(<MemoryRouter><AllTools /></MemoryRouter>); });
}

async function search(text: string) {
  const input = node.querySelector('input')!;
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, text);
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
}

const links = () => [...node.querySelectorAll('a')].map((a) => a.getAttribute('href'));

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  mocks.role = 'owner';
  mocks.get.mockResolvedValue({ logistics: false, compliance: true });
  resetServerModulesCache();
});
afterEach(async () => {
  await act(async () => root.unmount());
  node.remove();
  useLanguageStore.setState({ lang: 'en' });
});

describe('All tools', () => {
  it('lists screens and reports, and names what is switched off without linking to it', async () => {
    await show();
    expect(links()).toEqual(expect.arrayContaining(['/finance/planning', '/compliance', '/insights/money-owed']));
    expect(links()).not.toContain('/logistics');
    expect(node.querySelector('[aria-labelledby="tools-off"]')?.textContent).toContain('Logistics');
  });

  it('finds a tool by what it does, not only by its name', async () => {
    await show();
    await search('invoices');
    expect(links()).toEqual(['/insights/money-owed']);
    await search('zzz');
    expect(node.textContent).toContain('Nothing matches that');
  });

  it('ignores accents in Spanish', async () => {
    useLanguageStore.setState({ lang: 'es' });
    await show();
    await search('planificacion');
    expect(links()).toEqual(['/finance/planning']);
  });

  it('never shows a role something outside its own screens', async () => {
    mocks.role = 'warehouse';
    await show();
    expect(links()).toEqual(['/inventory', '/report-studio', '/tasks', '/team-link', '/knowledge', '/onboarding', '/account-security']);
  });
});
