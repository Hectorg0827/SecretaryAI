import { act, type ReactNode } from 'react';
import { createRoot } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';

const auth = vi.hoisted(() => ({ role: 'owner' }));
vi.mock('../hooks/useAuth', () => ({ useAuth: () => ({ role: auth.role, hasPermission: () => true, isAuthenticated: true }) }));
vi.mock('../lib/api', () => ({ api: { get: vi.fn(() => new Promise(() => {})), compliance: new Proxy({}, { get: () => () => new Promise(() => {}) }) } }));
import { WarehousePreviews } from '../components/logistics/WarehousePreviews';
import { Compliance } from './Compliance';

const text = async (node: ReactNode) => {
  const box = document.createElement('div'); document.body.appendChild(box); const root = createRoot(box);
  await act(async () => { root.render(<MemoryRouter>{node}</MemoryRouter>); });
  const out = box.textContent ?? ''; await act(async () => root.unmount()); box.remove(); return out;
};
afterEach(() => { auth.role = 'owner'; });

describe('Every job role only sees tools that work for it', () => {
  it('gives warehouse staff the warehouse checks', async () => {
    auth.role = 'warehouse';
    expect(await text(<WarehousePreviews />)).not.toContain('not available for your role');
  });
  it('hides the pricing-source tab from compliance staff only', async () => {
    expect(await text(<Compliance />)).toContain('Price Posting');
    auth.role = 'compliance';
    expect(await text(<Compliance />)).not.toContain('Price Posting');
  });
});
