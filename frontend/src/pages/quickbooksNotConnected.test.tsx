import { act, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const auth = vi.hoisted(() => ({ role: 'owner' }));
vi.mock('../hooks/useAuth', () => ({
  useAuth: () => ({
    role: auth.role, hasPermission: () => true, canDraftPO: false, canApprove: false, canAccessChat: false,
  }),
}));

import { Accounts } from './Accounts';
import { Dashboard } from './Dashboard';
import { Inventory } from './Inventory';
import { SalesDesk } from './SalesDesk';

let root: Root | undefined;
let container: HTMLDivElement | undefined;

function answer(status: number, body: unknown) {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ status, ok: false, json: async () => body }));
}

async function mount(node: ReactNode) {
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => { root?.render(<MemoryRouter>{node}</MemoryRouter>); });
  for (let i = 0; i < 10; i += 1) {
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
  }
  return container;
}

const NOT_CONNECTED = { detail: { code: 'quickbooks_not_connected', message: 'Connect QuickBooks to see this' } };

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  auth.role = 'owner';
});
afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  root = undefined;
  container?.remove();
  vi.unstubAllGlobals();
  localStorage.clear();
});

describe.each([
  ['Accounts', <Accounts />, 'could not be loaded'],
  ['Inventory', <Inventory />, 'could not be loaded'],
  ['Sales Desk', <SalesDesk />, 'Source unavailable'],
  ['Dashboard', <Dashboard />, 'Dashboard summary unavailable'],
])('%s before QuickBooks is connected', (_name, page, outageText) => {
  it('offers to connect QuickBooks instead of showing an error', async () => {
    answer(409, NOT_CONNECTED);
    const node = await mount(page);
    expect(node.textContent).toContain('QuickBooks is not connected yet');
    expect(node.querySelector('a[href="/settings?tab=integrations"]')).not.toBeNull();
    expect(node.textContent).not.toContain(outageText);
  });

  it('still reports a real outage as an error', async () => {
    answer(503, { detail: 'Source unavailable' });
    const node = await mount(page);
    expect(node.textContent).toContain(outageText);
    expect(node.textContent).not.toContain('QuickBooks is not connected yet');
  });
});

it('sends people who cannot open Connectors to their owner', async () => {
  auth.role = 'sales_rep';
  answer(409, NOT_CONNECTED);
  const node = await mount(<Accounts />);
  expect(node.textContent).toContain('Ask your company owner');
  expect(node.querySelector('a[href="/settings?tab=integrations"]')).toBeNull();
});
