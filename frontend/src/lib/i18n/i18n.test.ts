import { beforeEach, describe, expect, it, vi } from 'vitest';
import { en } from './en';
import { es } from './es';
import {
  formatCurrency, formatDate, formatNumber, toLang, translate, useLanguageStore,
} from './index';

const placeholders = (text: string) => (text.match(/\{(\w+)\}/g) ?? []).sort();

describe('translations', () => {
  it('every English key exists in Spanish (no missing translations)', () => {
    const missing = Object.keys(en).filter((key) => !(key in es));
    expect(missing).toEqual([]);
  });

  it('Spanish has no extra keys and no empty strings', () => {
    const extra = Object.keys(es).filter((key) => !(key in en));
    expect(extra).toEqual([]);
    const empty = Object.entries(es).filter(([, value]) => !value.trim()).map(([key]) => key);
    expect(empty).toEqual([]);
  });

  it('Spanish keeps the same {placeholders} as English', () => {
    const mismatched = (Object.keys(en) as (keyof typeof en)[])
      .filter((key) => placeholders(en[key]).join() !== placeholders(es[key]).join());
    expect(mismatched).toEqual([]);
  });

  it('fills placeholders and falls back to English', () => {
    expect(translate('es', 'nav.unreadBadge', { count: 3 })).toContain('3 elementos');
    expect(translate('en', 'sidebar.signOut')).toBe('Sign out');
    expect(translate('es', 'sidebar.signOut')).toBe('Cerrar sesión');
  });
});

describe('language selection', () => {
  beforeEach(() => {
    localStorage.clear();
    useLanguageStore.setState({ lang: 'en' });
  });

  it('maps server names and codes', () => {
    expect(toLang('Spanish')).toBe('es');
    expect(toLang('es-MX')).toBe('es');
    expect(toLang('English')).toBe('en');
    expect(toLang(undefined)).toBe('en');
  });

  it('persists the choice locally and sets <html lang>', () => {
    useLanguageStore.getState().setLang('es');
    expect(localStorage.getItem('lionbi_language')).toBe('es');
    expect(document.documentElement.lang).toBe('es');
  });

  it('chooseLanguage saves to the profile and reports failure', async () => {
    const { api } = await import('../api');
    const { chooseLanguage } = await import('./sync');
    const spy = vi.spyOn(api.settings, 'updateMyLanguage').mockResolvedValueOnce(
      { status: 'updated', preferred_language: 'Spanish' });
    expect(await chooseLanguage('es')).toBe(true);
    expect(spy).toHaveBeenCalledWith('Spanish');
    spy.mockRejectedValueOnce(new Error('offline'));
    expect(await chooseLanguage('en')).toBe(false);
    expect(useLanguageStore.getState().lang).toBe('en');
  });

  it('adopts the server language when this device has no choice', async () => {
    const { api } = await import('../api');
    const { syncLanguageWithServer } = await import('./sync');
    vi.spyOn(api.settings, 'getMyLanguage').mockResolvedValueOnce({ preferred_language: 'Spanish' });
    await syncLanguageWithServer();
    expect(useLanguageStore.getState().lang).toBe('es');
  });
});

describe('locale formatting', () => {
  it('formats numbers, currency and dates per language', () => {
    expect(formatNumber('en', 1234.5)).toBe('1,234.5');
    expect(formatNumber('es', 1234.5)).toMatch(/1[,.\s\u00a0]?234[.,]5/);
    expect(formatCurrency('en', 12.5)).toBe('$12.50');
    expect(formatCurrency('es', 12.5)).toContain('12.50');
    const d = new Date(Date.UTC(2026, 11, 22, 12));
    expect(formatDate('es', d, { month: 'long', timeZone: 'UTC' })).toBe('diciembre');
    expect(formatDate('en', d, { month: 'long', timeZone: 'UTC' })).toBe('December');
  });
});
