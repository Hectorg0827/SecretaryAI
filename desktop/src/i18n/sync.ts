/**
 * Desktop language sync with the person's profile (same rules as the web
 * app's frontend/src/lib/i18n/sync.ts):
 *  - only an explicit, not-yet-saved choice (pending) is written to the
 *    profile; a cached or company-inherited language is never pushed back;
 *  - saves run in the order chosen; a profile read that finishes after a
 *    newer choice is ignored;
 *  - a save only counts when the server answers 2xx.
 */
import { authFetch } from '../auth';
import { toLang, useLanguageStore, type Lang } from './index';

export const PENDING_LANGUAGE_KEY = 'lionbi_language_pending';

function readPending(): Lang | null {
  try {
    const value = localStorage.getItem(PENDING_LANGUAGE_KEY);
    return value ? toLang(value) : null;
  } catch { return null; }
}

function writePending(lang: Lang | null) {
  try {
    if (lang) localStorage.setItem(PENDING_LANGUAGE_KEY, lang);
    else localStorage.removeItem(PENDING_LANGUAGE_KEY);
  } catch { /* ignore */ }
}

export function clearPendingLanguage() { writePending(null); }

let choiceSeq = 0;
let saveChain: Promise<boolean> = Promise.resolve(true);

function queueSave(lang: Lang): Promise<boolean> {
  const run = saveChain.then(() => authFetch('/api/settings/me/language', {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ preferred_language: lang === 'es' ? 'Spanish' : 'English' }),
  })).then((res) => res.ok, () => false);
  saveChain = run;
  return run;
}

async function savePending(lang: Lang): Promise<boolean> {
  const ok = await queueSave(lang);
  if (ok && readPending() === lang) writePending(null);
  return ok;
}

/** Change the language now; when signed in, save it. False = not saved (stays pending). */
export async function chooseLanguage(lang: Lang, { signedIn }: { signedIn: boolean }): Promise<boolean> {
  choiceSeq += 1;
  useLanguageStore.getState().setLang(lang);
  writePending(lang);
  if (!signedIn) return true;
  return savePending(lang);
}

/**
 * After sign-in: save a pending choice (e.g. made on the login screen),
 * otherwise show the language the profile resolves to.
 * Returns false only when a pending choice could not be saved.
 */
export async function syncLanguageWithServer(): Promise<boolean> {
  const pending = readPending();
  if (pending) return savePending(pending);
  const startedAt = choiceSeq;
  try {
    const res = await authFetch('/api/settings/me/language');
    if (!res.ok) return true;
    const body = await res.json();
    if (startedAt !== choiceSeq || readPending()) return true;
    if (body?.preferred_language) useLanguageStore.getState().setLang(toLang(body.preferred_language));
  } catch { /* offline: keep the current language */ }
  return true;
}
