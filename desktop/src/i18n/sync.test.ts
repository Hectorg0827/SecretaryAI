import { beforeEach, describe, expect, it, vi } from 'vitest';

const authFetch = vi.fn();
vi.mock('../auth', () => ({ authFetch: (...a: unknown[]) => authFetch(...a) }));

import { useLanguageStore } from './index';
import { chooseLanguage, syncLanguageWithServer } from './sync';

const ok = (body: unknown = {}) => ({ ok: true, status: 200, json: async () => body });
const fail = (status = 500) => ({ ok: false, status, json: async () => ({}) });
const patches = () => authFetch.mock.calls.filter(([, o]) => (o as RequestInit | undefined)?.method === 'PATCH')
  .map(([, o]) => JSON.parse(String((o as RequestInit).body)).preferred_language);

beforeEach(() => {
  authFetch.mockReset();
  localStorage.clear();
  useLanguageStore.setState({ lang: 'en' });
});

describe('desktop language sync', () => {
  it('saves a login-screen choice to the profile after sign-in', async () => {
    await chooseLanguage('es', { signedIn: false });
    expect(authFetch).not.toHaveBeenCalled();
    authFetch.mockResolvedValueOnce(ok());
    expect(await syncLanguageWithServer()).toBe(true);
    expect(patches()).toEqual(['Spanish']);
    expect(localStorage.getItem('lionbi_language_pending')).toBeNull();
  });

  it('a non-2xx save is a failure and the choice stays pending for retry', async () => {
    authFetch.mockResolvedValueOnce(fail(503));
    expect(await chooseLanguage('es', { signedIn: true })).toBe(false);
    expect(localStorage.getItem('lionbi_language_pending')).toBe('es');
    authFetch.mockResolvedValueOnce(fail(500));
    expect(await syncLanguageWithServer()).toBe(false);
  });

  it('a cached language is not pushed; the profile language is adopted', async () => {
    localStorage.setItem('lionbi_language', 'en');
    authFetch.mockResolvedValueOnce(ok({ preferred_language: 'Spanish' }));
    await syncLanguageWithServer();
    expect(patches()).toEqual([]);
    expect(useLanguageStore.getState().lang).toBe('es');
  });

  it('a slow profile read does not revert a newer choice', async () => {
    let answer!: (v: unknown) => void;
    authFetch.mockReturnValueOnce(new Promise((r) => { answer = r; }));
    authFetch.mockResolvedValueOnce(ok());
    const sync = syncLanguageWithServer();
    await chooseLanguage('es', { signedIn: true });
    answer(ok({ preferred_language: 'English' }));
    await sync;
    expect(useLanguageStore.getState().lang).toBe('es');
  });

  it('tags the page with a stored Spanish choice from startup', async () => {
    localStorage.setItem('lionbi_language', 'es');
    document.documentElement.lang = 'en';
    vi.resetModules();
    await import('./index');
    expect(document.documentElement.lang).toBe('es');
  });
});
