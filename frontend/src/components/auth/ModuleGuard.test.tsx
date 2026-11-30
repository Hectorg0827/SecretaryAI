import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({ get: vi.fn() }));
vi.mock('../../lib/api', () => ({ api: { get: mocks.get } }));

import { resetServerModulesCache } from '../../lib/modules';
import { ModuleGuard } from './RouteGuards';

let root: Root | undefined;
let container: HTMLDivElement | undefined;

async function visitLogistics() {
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => {
    root?.render(
      <MemoryRouter initialEntries={['/logistics']}>
        <Routes>
          <Route path="/" element={<div>Home</div>} />
          <Route path="/logistics" element={
            <ModuleGuard module="logistics"><div>Logistics page</div></ModuleGuard>
          } />
        </Routes>
      </MemoryRouter>,
    );
  });
  return container.textContent ?? '';
}

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  vi.clearAllMocks();
  resetServerModulesCache();
});

afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  root = undefined;
  container?.remove();
  container = undefined;
});

describe('ModuleGuard (plan step 1.6)', () => {
  it('sends an old bookmark home when the server has the module off', async () => {
    mocks.get.mockResolvedValue({ logistics: false, compliance: true, computer_use: false });
    expect(await visitLogistics()).toBe('Home');
  });

  it('shows the page when the server has the module on', async () => {
    mocks.get.mockResolvedValue({ logistics: true, compliance: false, computer_use: false });
    expect(await visitLogistics()).toBe('Logistics page');
  });

  it('sends the visitor home when the module check fails', async () => {
    mocks.get.mockRejectedValue(new Error('offline'));
    expect(await visitLogistics()).toBe('Home');
  });
});
