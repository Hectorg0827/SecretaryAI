import { describe, expect, it } from 'vitest';
import { periodProblem, periodQuery, rangeOf } from './period';

describe('periods', () => {
  const now = new Date(2027, 0, 15, 12);
  it.each([
    ['mtd', '2027-01-01', '2027-01-15'], ['last_month', '2026-12-01', '2026-12-31'], ['next_month', '2027-02-01', '2027-02-28'],
    ['qtd', '2027-01-01', '2027-01-15'], ['last_quarter', '2026-10-01', '2026-12-31'], ['ytd', '2027-01-01', '2027-01-15'],
    ['last_year', '2026-01-01', '2026-12-31'], ['30d', '2026-12-17', '2027-01-15'], ['90d', '2026-10-18', '2027-01-15'],
    ['last_12m', '2026-01-16', '2027-01-15'],
  ] as const)('%s crosses the new year correctly', (id, start, end) => expect(rangeOf(id, now)).toEqual([start, end]));

  it('the month after January 31 is February, not March', () => {
    expect(rangeOf('next_month', new Date(2028, 0, 31, 12))).toEqual(['2028-02-01', '2028-02-29']);
  });

  it('says why dates cannot be used', () => {
    expect(periodProblem({ start: '2026-12-01', end: '2026-12-31' }, now)).toBeNull();
    expect(periodProblem({ start: '2026-02-30', end: '2026-12-31' }, now)).toContain('both dates');
    expect(periodProblem({ start: '', end: '2026-12-31' }, now)).toContain('both dates');
    expect(periodProblem({ start: '2026-12-31', end: '2026-12-01' }, now)).toContain('after the last');
    expect(periodProblem({ start: '2026-12-31', end: '2027-02-01' }, now)).toContain('up to today');
    expect(periodProblem({ start: '2025-01-01', end: '2026-12-31' }, now)).toContain('one year');
  });

  it('links with a name the other screens know, or with the dates', () => {
    expect(periodQuery({ id: 'last_quarter', start: 'a', end: 'b' })).toBe('period=last_quarter');
    expect(periodQuery({ id: 'last_year', start: '2026-01-01', end: '2026-12-31' })).toBe('period=custom&from=2026-01-01&to=2026-12-31');
  });
});
