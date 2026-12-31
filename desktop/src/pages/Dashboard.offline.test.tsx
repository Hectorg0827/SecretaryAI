import React, { act } from 'react';
import { createRoot } from 'react-dom/client';
import { describe, it, expect, beforeEach, vi } from 'vitest';

const invokeMock = vi.fn();
vi.mock('@tauri-apps/api/core', () => ({ invoke: (...a: any[]) => invokeMock(...a) }));
vi.mock('@tauri-apps/plugin-shell', () => ({ open: vi.fn() }));

import { saveToken } from '../auth';
import Dashboard from './Dashboard';

const b = (o: object) => btoa(JSON.stringify(o)).replace(/=+$/, '');
const TOKEN = `${b({ alg: 'none' })}.${b({ sub: 'user-1', company_id: 'company-1' })}.sig`;
const SAVED: Record<string, unknown> = {
  dashboard: { revenue_mtd: '12500.00' },
  accounts: { accounts: [{ name: 'Synthetic Grocer' }] },
  inventory: { items: [{ product_name: 'Synthetic Olive Oil' }] },
  briefing: { sections: [] },
  recent_chat: { conversations: [{ title: 'Synthetic chat' }] },
};

async function flush() {
  for (let i = 0; i < 6; i += 1) await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
}

beforeEach(async () => {
  document.body.innerHTML = '';
  invokeMock.mockReset();
  invokeMock.mockImplementation(async (cmd: string, args: { kind?: string }) => (
    cmd === 'load_offline_snapshot' ? { data: SAVED[args.kind ?? ''], fetched_at: '2026-12-21T08:00:00Z' } : undefined));
  await saveToken(TOKEN);
  vi.stubGlobal('fetch', vi.fn(async () => { throw new TypeError('Failed to fetch'); }));
});

describe('desktop dashboard offline', () => {
  it('shows saved data with an offline banner instead of an error', async () => {
    const el = document.createElement('div');
    document.body.appendChild(el);
    await act(async () => { createRoot(el).render(<Dashboard onSignOut={() => {}} />); });
    await flush();
    const banner = el.querySelector('[aria-label="Offline"]');
    expect(banner?.textContent).toMatch(/^Offline — data as of /);
    expect(el.textContent).toContain('12500.00');
    expect(el.textContent).toContain('Synthetic Grocer');
    expect(el.textContent).toContain('Synthetic Olive Oil');
    expect(el.textContent).toContain('Synthetic chat');
    expect(el.textContent).not.toContain("Can't load data right now");
  });
});
