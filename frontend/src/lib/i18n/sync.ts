/**
 * Server sync for the person's language (kept apart so tests can mock api).
 *
 * Two different things are kept on the device:
 *  - `lionbi_language`: the language the screen shows now (a display cache;
 *    it may simply mirror what the profile said last time), and
 *  - `lionbi_language_pending`: an explicit choice the person made that has
 *    not been saved to their profile yet (for example on the login page, or
 *    while offline).
 * Only a pending explicit choice is ever written to the profile. A cached or
 * inherited (company) language is never pushed back as a personal choice.
 */
import { api } from '../api';
import { toLang, toServerLanguage, useLanguageStore, type Lang } from './index';

export const PENDING_LANGUAGE_KEY = 'lionbi_language_pending';

function readPending(): Lang | null {
  try {
    const value = localStorage.getItem(PENDING_LANGUAGE_KEY);
    return value ? toLang(value) : null;
  } catch {
    return null;
  }
}

function writePending(lang: Lang | null) {
  try {
    if (lang) localStorage.setItem(PENDING_LANGUAGE_KEY, lang);
    else localStorage.removeItem(PENDING_LANGUAGE_KEY);
  } catch { /* private mode */ }
}

/** Forget an unsaved choice (on sign-out, so it cannot reach the next account). */
export function clearPendingLanguage() {
  writePending(null);
}

// Every explicit choice bumps this, so a profile read that started earlier
// can tell it is stale and must not overwrite the newer choice.
let choiceSeq = 0;
// Profile saves run one after another, in the order the choices were made,
// so an older save can never land after a newer one.
let saveChain: Promise<boolean> = Promise.resolve(true);

function queueSave(lang: Lang): Promise<boolean> {
  const run = saveChain.then(() => api.settings.updateMyLanguage(toServerLanguage(lang)))
    .then(() => true, () => false);
  saveChain = run;
  return run;
}

async function savePending(lang: Lang): Promise<boolean> {
  const ok = await queueSave(lang);
  // Clear only if no newer choice was made while this save was in flight.
  if (ok && readPending() === lang) writePending(null);
  return ok;
}

/**
 * Change the language now and, when signed in, save it to the person's
 * profile. Returns false when the server could not save it; the choice then
 * stays pending and is retried on the next sync.
 */
export async function chooseLanguage(lang: Lang, { signedIn = true } = {}): Promise<boolean> {
  choiceSeq += 1;
  useLanguageStore.getState().setLang(lang);
  writePending(lang);
  if (!signedIn) return true;
  return savePending(lang);
}

/**
 * After sign-in (and on app load): push a pending explicit choice to the
 * profile; otherwise show the language the profile resolves to (the
 * person's own choice, else the company's).
 */
export async function syncLanguageWithServer(): Promise<void> {
  const pending = readPending();
  if (pending) {
    await savePending(pending);
    return;
  }
  const startedAt = choiceSeq;
  let serverLanguage: string;
  try {
    serverLanguage = (await api.settings.getMyLanguage()).preferred_language;
  } catch {
    return; /* offline or older server: keep the current language */
  }
  // A choice made while the read was in flight wins over the older answer.
  if (startedAt !== choiceSeq || readPending()) return;
  useLanguageStore.getState().setLang(toLang(serverLanguage));
}
