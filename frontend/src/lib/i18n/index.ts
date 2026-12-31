/**
 * In-house English / Spanish translation helper for the Lion BI web app.
 *
 * - English is the default. Spanish is Latin-American business Spanish.
 * - The chosen language is kept in localStorage (instant on next load, also
 *   on the login page) and, once signed in, saved to the person's own
 *   profile through /api/settings/me/language so Lola and the morning
 *   briefing follow the same choice.
 * - `es` is typed as Record<TranslationKey, string>, so a missing Spanish
 *   string is a TypeScript error; i18n.test.ts checks it again at runtime.
 */
import { create } from 'zustand';
import { en, type TranslationKey } from './en';
import { es } from './es';

export type Lang = 'en' | 'es';
export type { TranslationKey };

export const LANGUAGES: { code: Lang; label: string; serverName: 'English' | 'Spanish' }[] = [
  { code: 'en', label: 'English', serverName: 'English' },
  { code: 'es', label: 'Español', serverName: 'Spanish' },
];

export const DICTIONARIES: Record<Lang, Record<TranslationKey, string>> = { en, es };

const STORAGE_KEY = 'lionbi_language';

/** 'Spanish' | 'es' | 'Español' -> 'es'; anything else -> 'en'. */
export function toLang(value: unknown): Lang {
  if (typeof value !== 'string') return 'en';
  const v = value.trim().toLowerCase();
  return v === 'es' || v.startsWith('es-') || v === 'spanish' || v === 'español' || v === 'espanol'
    ? 'es' : 'en';
}

export function toServerLanguage(lang: Lang): 'English' | 'Spanish' {
  return lang === 'es' ? 'Spanish' : 'English';
}

function readStoredLang(): Lang {
  try {
    const stored = typeof localStorage !== 'undefined' ? localStorage.getItem(STORAGE_KEY) : null;
    return stored ? toLang(stored) : 'en';
  } catch {
    return 'en';
  }
}

function applyDocumentLang(lang: Lang) {
  if (typeof document !== 'undefined') document.documentElement.lang = lang === 'es' ? 'es' : 'en';
}

export type TranslateParams = Record<string, string | number>;

/** Pure translator, usable outside React (toasts, helpers, tests). */
export function translate(lang: Lang, key: TranslationKey, params?: TranslateParams): string {
  const template = DICTIONARIES[lang][key] ?? en[key] ?? key;
  if (!params) return template;
  return template.replace(/\{(\w+)\}/g, (match, name: string) =>
    name in params ? String(params[name]) : match);
}

interface LanguageState {
  lang: Lang;
  setLang: (lang: Lang) => void;
}

export const useLanguageStore = create<LanguageState>((set) => ({
  lang: readStoredLang(),
  setLang: (lang) => {
    try { localStorage.setItem(STORAGE_KEY, lang); } catch { /* private mode */ }
    applyDocumentLang(lang);
    set({ lang });
  },
}));

applyDocumentLang(useLanguageStore.getState().lang);

/** Current language outside React. */
export function currentLang(): Lang {
  return useLanguageStore.getState().lang;
}

/** Translate with the current language outside React (e.g. toast text). */
export function tr(key: TranslationKey, params?: TranslateParams): string {
  return translate(currentLang(), key, params);
}

/**
 * One-off text for a single screen, with both languages side by side:
 * `tl('Try again', 'Intentar de nuevo')`. Both are required, so neither can be
 * forgotten. Call it while rendering (never in a module-level constant), and
 * call `useT()` in the page so it redraws when the language changes.
 */
export function tl(english: string, spanish: string): string {
  return currentLang() === 'es' ? spanish : english;
}

export function localeFor(lang: Lang): string {
  return lang === 'es' ? 'es-419' : 'en-US';
}

export function formatNumber(lang: Lang, value: number, options?: Intl.NumberFormatOptions): string {
  return new Intl.NumberFormat(localeFor(lang), options).format(value);
}

/** Display-only currency formatting. Amounts are computed elsewhere (exact). */
export function formatCurrency(lang: Lang, value: number, currency = 'USD',
  options?: Intl.NumberFormatOptions): string {
  return new Intl.NumberFormat(localeFor(lang), { style: 'currency', currency, ...options }).format(value);
}

export function formatDate(lang: Lang, value: Date | string | number,
  options: Intl.DateTimeFormatOptions = { year: 'numeric', month: 'short', day: 'numeric' }): string {
  // A plain calendar date must not slip to the day before in the Americas.
  const date = value instanceof Date ? value
    : new Date(typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value) ? `${value}T00:00:00` : value);
  if (Number.isNaN(date.getTime())) return String(value);
  return new Intl.DateTimeFormat(localeFor(lang), options).format(date);
}

/** React hook: `const { t, lang } = useT();` re-renders on language change. */
export function useT() {
  const lang = useLanguageStore((s) => s.lang);
  return {
    lang,
    t: (key: TranslationKey, params?: TranslateParams) => translate(lang, key, params),
    formatNumber: (value: number, options?: Intl.NumberFormatOptions) => formatNumber(lang, value, options),
    formatCurrency: (value: number, currency?: string, options?: Intl.NumberFormatOptions) =>
      formatCurrency(lang, value, currency, options),
    formatDate: (value: Date | string | number, options?: Intl.DateTimeFormatOptions) =>
      formatDate(lang, value, options),
  };
}
