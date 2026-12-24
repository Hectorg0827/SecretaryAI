import { afterEach, expect, it, vi } from 'vitest';
import { api } from '../lib/api';
import { useAccountNoticeStore } from './accountNoticeStore';
import { whyLolaFailed } from './chatStore';
import { useLanguageStore } from '../lib/i18n';

afterEach(() => { vi.unstubAllGlobals(); useLanguageStore.getState().setLang('en'); });

const answer = (status: number, body: unknown) => vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(body), { status })));

it('notices an ended plan and an expired QuickBooks sign-in from any request', async () => {
  answer(402, { detail: 'No active subscription.' });
  await expect(api.get('/x')).rejects.toThrow('No active subscription');
  expect(useAccountNoticeStore.getState().subscriptionEnded).toBe(true);
  answer(503, { error: 'qbo_reconnect_required', message: 'QuickBooks needs to be reconnected' });
  await expect(api.get('/x')).rejects.toMatchObject({ code: 'qbo_reconnect_required' });
  expect(useAccountNoticeStore.getState().quickBooksExpired).toBe(true);
});

it('tells the person why Lola could not answer, in their language', () => {
  expect(whyLolaFailed(new Error('This business data requires a higher permission'))).toContain('higher permission');
  expect(whyLolaFailed(new TypeError('Failed to fetch'))).toContain('internet');
  useLanguageStore.getState().setLang('es');
  expect(whyLolaFailed(new Error('This business data requires a higher permission'))).toContain('puesto');
  expect(whyLolaFailed(new Error('No active subscription. Please subscribe to continue.'))).toContain('plan');
});
