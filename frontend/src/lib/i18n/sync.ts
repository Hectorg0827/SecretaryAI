/** Server sync for the person's language (kept apart so tests can mock api). */
import { api } from '../api';
import { toLang, toServerLanguage, useLanguageStore, type Lang } from './index';

/**
 * Change the language now, then save it to the signed-in person's profile.
 * Returns false when the server could not save it (the local choice stays).
 */
export async function chooseLanguage(lang: Lang, { signedIn = true } = {}): Promise<boolean> {
  useLanguageStore.getState().setLang(lang);
  if (!signedIn) return true;
  try {
    await api.settings.updateMyLanguage(toServerLanguage(lang));
    return true;
  } catch {
    return false;
  }
}

/**
 * After sign-in: if this device has no explicit choice yet, adopt the
 * language saved on the server. A choice made on this device (for example
 * on the login page) is pushed to the server instead.
 */
export async function syncLanguageWithServer(): Promise<void> {
  let local: string | null = null;
  try { local = localStorage.getItem('lionbi_language'); } catch { /* ignore */ }
  try {
    if (local) {
      const res = await api.settings.getMyLanguage();
      if (toLang(res.preferred_language) !== toLang(local)) {
        await api.settings.updateMyLanguage(toServerLanguage(toLang(local)));
      }
      return;
    }
    const res = await api.settings.getMyLanguage();
    useLanguageStore.getState().setLang(toLang(res.preferred_language));
  } catch {
    /* offline or older server: keep the local language */
  }
}
