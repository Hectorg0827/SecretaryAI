import { describe, expect, it } from 'vitest';
import { en } from './en';
import { es } from './es';
import { toLang, translate } from './index';

const holes = (s: string) => (s.match(/\{(\w+)\}/g) ?? []).sort().join();

describe('desktop translations', () => {
  it('every English key exists in Spanish', () => {
    expect(Object.keys(en).filter((k) => !(k in es))).toEqual([]);
    expect(Object.keys(es).filter((k) => !(k in en))).toEqual([]);
  });
  it('no empty Spanish strings and same placeholders', () => {
    for (const k of Object.keys(en) as (keyof typeof en)[]) {
      expect(es[k].trim(), k).not.toBe('');
      expect(holes(es[k]), k).toBe(holes(en[k]));
    }
  });
  it('translates with params', () => {
    expect(translate('es', 'setup.iCanSee', { state: 'QB' })).toBe('Puedo ver: QB');
    expect(toLang('Spanish')).toBe('es');
  });
});
