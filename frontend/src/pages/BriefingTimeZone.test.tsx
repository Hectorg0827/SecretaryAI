// @vitest-environment happy-dom
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api } from '../lib/api';
import { timeZoneOptions } from '../lib/timeZones';
import { BriefingSection } from './Settings';

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
let root: Root | undefined;
let host: HTMLElement | undefined;
afterEach(async () => {
  await act(async () => { root?.unmount(); });
  host?.remove();
  vi.restoreAllMocks();
});

describe('morning briefing time zone', () => {
  it('shows the saved zone and saves the one the owner picks', async () => {
    vi.spyOn(api.settings, 'getCompany').mockResolvedValue({
      settings: { timezone: 'America/Chicago', alert_email: 'owner@example.com' }, company_id: 'c',
    } as Awaited<ReturnType<typeof api.settings.getCompany>>);
    vi.spyOn(api, 'get').mockResolvedValue({ email: 'owner@example.com' });
    const save = vi.spyOn(api.settings, 'updateCompany').mockResolvedValue(undefined as never);
    host = document.body.appendChild(document.createElement('div'));
    root = createRoot(host);
    await act(async () => { root!.render(<MemoryRouter><BriefingSection /></MemoryRouter>); });

    const select = host.querySelector<HTMLSelectElement>('#briefing-timezone')!;
    expect(select.value).toBe('America/Chicago');
    expect(host.textContent).toContain('6:00 AM');
    await act(async () => {
      select.value = 'America/Los_Angeles';
      select.dispatchEvent(new Event('change', { bubbles: true }));
    });
    await act(async () => {
      host!.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    });
    expect(save).toHaveBeenCalledWith(expect.objectContaining({ timezone: 'America/Los_Angeles' }));
  });

  it('never drops a saved zone the browser does not list, and lists each zone once', () => {
    const zones = timeZoneOptions('Asia/Calcutta');
    expect(zones).toContain('Asia/Calcutta');
    expect(new Set(zones).size).toBe(zones.length);
    expect(zones[0]).toBe('America/New_York');
  });
});
