/**
 * English / Spanish strings for the desktop companion. Same approach as the
 * web app (frontend/src/lib/i18n): flat keys in en.ts, es.ts typed against
 * them, {name} placeholders, choice kept on this computer.
 */
import { create } from 'zustand';
import { en, type TranslationKey } from './en';
import { es } from './es';

export type Lang = 'en' | 'es';
export type { TranslationKey };
export const DICTIONARIES: Record<Lang, Record<TranslationKey, string>> = { en, es };
const STORAGE_KEY = 'lionbi_language';

export function toLang(value: unknown): Lang {
  if (typeof value !== 'string') return 'en';
  const v = value.trim().toLowerCase();
  return v === 'es' || v.startsWith('es-') || v === 'spanish' || v === 'español' || v === 'espanol' ? 'es' : 'en';
}

function stored(): Lang {
  try { return toLang(localStorage.getItem(STORAGE_KEY) ?? 'en'); } catch { return 'en'; }
}

export function translate(lang: Lang, key: TranslationKey, params?: Record<string, string | number>): string {
  const template = DICTIONARIES[lang][key] ?? en[key] ?? key;
  return params ? template.replace(/\{(\w+)\}/g, (m, n: string) => (n in params ? String(params[n]) : m)) : template;
}

export const useLanguageStore = create<{ lang: Lang; setLang: (lang: Lang) => void }>((set) => ({
  lang: stored(),
  setLang: (lang) => {
    try { localStorage.setItem(STORAGE_KEY, lang); } catch { /* ignore */ }
    if (typeof document !== 'undefined') document.documentElement.lang = lang;
    set({ lang });
  },
}));

// Tag the page with the stored language from the start (index.html says "en").
if (typeof document !== 'undefined') document.documentElement.lang = useLanguageStore.getState().lang;

export function tr(key: TranslationKey, params?: Record<string, string | number>): string {
  return translate(useLanguageStore.getState().lang, key, params);
}

export function useT() {
  const lang = useLanguageStore((s) => s.lang);
  return { lang, t: (key: TranslationKey, params?: Record<string, string | number>) => translate(lang, key, params) };
}
