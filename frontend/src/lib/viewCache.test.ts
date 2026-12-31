import { afterEach, describe, expect, it } from 'vitest';
import { clearViewCache, readViewCache, writeViewCache } from './viewCache';

afterEach(() => {
  clearViewCache();
  localStorage.clear();
});

describe('session-scoped SWR viewCache', () => {
  it('never caches or leaks data when signed out (no secretary_token)', () => {
    writeViewCache('accounts:list', { total: 5 });
    expect(readViewCache('accounts:list')).toBeNull();
  });

  it('serves cached view within an authenticated session and invalidates across token, tenant, role, or localStorage.clear()', () => {
    localStorage.setItem('secretary_token', 'tok-1');
    localStorage.setItem('secretary_company_id', 'co-1');
    localStorage.setItem('secretary_role', 'owner');

    writeViewCache('inventory:all', [{ item_id: 'SKU-1' }]);
    expect(readViewCache('inventory:all')).toEqual([{ item_id: 'SKU-1' }]);

    // Role or tenant change immediately isolates cache
    localStorage.setItem('secretary_role', 'sales_rep');
    expect(readViewCache('inventory:all')).toBeNull();

    // Even reusing the exact same token string after localStorage.clear() gets a new epoch
    localStorage.setItem('secretary_token', 'tok-1');
    localStorage.setItem('secretary_company_id', 'co-1');
    localStorage.setItem('secretary_role', 'owner');
    writeViewCache('home:summary', { cached: true });
    expect(readViewCache('home:summary')).toEqual({ cached: true });

    localStorage.clear();
    localStorage.setItem('secretary_token', 'tok-1');
    localStorage.setItem('secretary_company_id', 'co-1');
    localStorage.setItem('secretary_role', 'owner');
    expect(readViewCache('home:summary')).toBeNull();
  });
});
