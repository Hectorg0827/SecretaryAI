import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { clearDeviceCopy, readDeviceCopy, writeDeviceCopy } from './deviceCopy';

const signIn = (sub: string, role = 'sales_rep', company_id = 'c1') =>
  localStorage.setItem('secretary_token', `x.${btoa(JSON.stringify({ sub, role, company_id }))}.x`);

beforeEach(() => { localStorage.clear(); vi.useFakeTimers({ now: new Date(2026, 11, 31, 9) }); });
afterEach(() => { vi.useRealTimers(); });

it('keeps several parts for the same rep on the same day', () => {
  signIn('rep-1');
  writeDeviceCopy('route', [1]);
  writeDeviceCopy('my-payments', { due_soon: 2 });
  expect(readDeviceCopy('route')).toEqual([1]);
  expect(readDeviceCopy('my-payments')).toEqual({ due_soon: 2 });
});

it.each([
  ['another rep', () => signIn('rep-2')],
  ['another company', () => signIn('rep-1', 'sales_rep', 'c2')],
  ['the next day', () => vi.setSystemTime(new Date(2027, 0, 1, 9))],
  ['signed out', () => localStorage.removeItem('secretary_token')],
  ['cleared', clearDeviceCopy],
])('is erased for %s', (_name, change) => {
  signIn('rep-1');
  writeDeviceCopy('route', [1]);
  change();
  expect(readDeviceCopy('route')).toBeNull();
  expect(localStorage.getItem('lionbi_rep_day')).toBeNull();
});

it('never keeps anything for an owner', () => {
  signIn('boss', 'owner');
  writeDeviceCopy('my-customers', { sales: '1' });
  expect(localStorage.getItem('lionbi_rep_day')).toBeNull();
});

it('reads a damaged copy as nothing', () => {
  signIn('rep-1');
  localStorage.setItem('lionbi_rep_day', '{oops');
  expect(readDeviceCopy('route')).toBeNull();
});
