import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  get: vi.fn(),
  patch: vi.fn(),
}));

vi.mock('../../lib/api', () => ({
  api: {
    get: mocks.get,
    patch: mocks.patch,
  },
}));

import {
  DEFAULT_DESKTOP_DOWNLOADS,
  OnboardingChecklist,
  detectUserOS,
} from './OnboardingChecklist';

let root: Root | null = null;
let container: HTMLDivElement | null = null;

async function renderChecklist(userId: string | null = 'user-1') {
  container = document.createElement('div');
  document.body.append(container);
  root = createRoot(container);
  await act(async () => {
    root?.render(
      <MemoryRouter>
        <OnboardingChecklist userId={userId} />
      </MemoryRouter>,
    );
  });
  return container;
}

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  localStorage.clear();
  vi.clearAllMocks();
});

afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  root = null;
  container?.remove();
  container = null;
});

describe('OnboardingChecklist for non-technical owners', () => {
  it('detects Windows and Mac platforms accurately for one-click downloads', () => {
    expect(detectUserOS('Mozilla/5.0 (Windows NT 10.0; Win64; x64)')).toBe('windows');
    expect(detectUserOS('Mozilla/5.0 (Macintosh; Intel Mac OS X 14_5)')).toBe('mac');
    expect(detectUserOS('Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)')).toBe('other');
  });

  it('renders plain-English steps, enables 1-click briefing, and supports solo mode + hide/restore', async () => {
    const initialPayload = {
      completed_steps: 1,
      total_steps: 4,
      is_complete: false,
      owner_email: 'owner@caribebev.com',
      alert_email: '',
      preferred_language: 'English',
      desktop_downloads: DEFAULT_DESKTOP_DOWNLOADS,
      steps: [
        {
          id: 'accounting',
          title: 'Connect your QuickBooks accounting',
          description: 'Link QuickBooks Online in one click.',
          completed: true,
          detail: 'QuickBooks Online connected',
        },
        {
          id: 'briefing',
          title: 'Turn on your daily morning briefing',
          description: 'Receive daily summary.',
          completed: false,
          detail: 'One click to send daily summaries',
        },
        {
          id: 'compliance',
          title: 'Add your permits & state licenses',
          description: 'Upload spreadsheet.',
          completed: false,
          detail: 'No permits added yet',
        },
        {
          id: 'team',
          title: 'Invite your team (or work solo)',
          description: 'Add staff.',
          completed: false,
          detail: 'Just you right now',
        },
      ],
    };

    mocks.get.mockResolvedValue(initialPayload);
    mocks.patch.mockResolvedValue({ status: 'updated' });

    const node = await renderChecklist('owner-99');
    expect(node.textContent).toContain('1 of 4 complete');
    expect(node.textContent).toContain('Turn On Daily Briefing to owner@caribebev.com');

    // Click 1-click briefing button
    const briefingBtn = [...node.querySelectorAll('button')].find((b) =>
      b.textContent?.includes('Turn On Daily Briefing to owner@caribebev.com'),
    );
    expect(briefingBtn).toBeDefined();
    await act(async () => {
      briefingBtn?.click();
    });
    expect(mocks.patch).toHaveBeenCalledWith('/api/settings/', {
      morning_briefing_enabled: true,
      alert_email: 'owner@caribebev.com',
      preferred_language: 'English',
      timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
    });

    // Click "I work solo for now" -> updates progress to 2 of 4
    const soloBtn = [...node.querySelectorAll('button')].find((b) =>
      b.textContent?.includes('I work solo for now'),
    );
    await act(async () => {
      soloBtn?.click();
    });
    expect(node.textContent).toContain('2 of 4 complete');
    expect(localStorage.getItem('lionbi:onboarding:solo:owner-99')).toBe('1');

    // Click "Hide for now" -> shows compact collapsed shortcut
    const hideBtn = [...node.querySelectorAll('button')].find((b) =>
      b.textContent?.includes('Hide for now'),
    );
    await act(async () => {
      hideBtn?.click();
    });
    expect(node.textContent).toContain('Continue 3-minute setup');
  });

  it('auto-hides completely once all setup steps are done', async () => {
    mocks.get.mockResolvedValue({
      completed_steps: 2,
      total_steps: 2,
      is_complete: true,
      owner_email: 'owner@caribebev.com',
      alert_email: 'owner@caribebev.com',
      preferred_language: 'English',
      desktop_downloads: DEFAULT_DESKTOP_DOWNLOADS,
      steps: [
        { id: 'accounting', title: 'Connect', description: '', completed: true, detail: 'Done' },
        { id: 'briefing', title: 'Briefing', description: '', completed: true, detail: 'Done' },
      ],
    });
    const node = await renderChecklist('owner-done');
    expect(node.querySelector('.lola-onboarding')).toBeNull();
  });
});
