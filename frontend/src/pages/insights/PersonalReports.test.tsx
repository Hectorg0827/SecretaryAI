import { describe, expect, it } from 'vitest';
import { goalAmounts, goalCents, goalPeriods, matchingGoals, type PeriodGoal } from './GoalScorecard';
import { cleanReports, reportHref, savedReportKey } from './MyReports';

const period = { start: '2026-10-01', deadline: '2026-12-31' };
const goal = { id: 'g', title: 'Quarter', status: 'active', goal_type: 'sales_target', metric: 'net_sales',
  period_start: period.start, deadline: period.deadline, currency: 'USD', target_value: '100.10',
  brands: [], states: [], blockers: [], created_via: 'web', confirmed_at: '2026-10-01',
  progress: { state: 'behind', metric: 'net_sales', target: '100.10', actual: '65.09', currency: 'USD',
    source: 'quickbooks', quality: { lines_skipped: 0 }, window: { start: period.start, end: '2026-12-28' },
    as_of: '2026-12-28T20:00:00Z', open_blockers: 0 } } satisfies PeriodGoal;
describe('period goal scorecard', () => {
  it('uses calendar year and quarter boundaries, including year rollover', () => {
    expect(goalPeriods(new Date(2026, 11, 28)).map(p => [p.start, p.deadline])).toEqual([['2026-01-01','2026-12-31'], ['2026-10-01','2026-12-31']]);
    expect(goalPeriods(new Date(2027, 0, 1))[1].deadline).toBe('2027-03-31');
  });
  it('never sums overlapping brand, territory, unconfirmed or wrong-period goals', () => {
    expect(matchingGoals([goal, {...goal, brands:['Brand']}, {...goal, status:'proposed'}, {...goal, period_start:'2026-01-01'}], period)).toEqual([goal]);
    expect(matchingGoals([goal, {...goal,id:'duplicate'}], period)).toHaveLength(2);
  });
  it('calculates missing amount in cents without treating unavailable data as zero', () => {
    expect(goalCents('0.01')).toBe(1);
    expect(goalAmounts(goal, period, '2026-12-28')).toMatchObject({target:10010, actual:6509, remaining:3501});
    expect(goalAmounts({...goal, progress:{...goal.progress, actual:'200.00'}},period,'2026-12-28').remaining).toBe(0);
    expect(goalAmounts({...goal, progress:null},period,'2026-12-28')).toMatchObject({target:10010,actual:null,remaining:null});
    expect(goalAmounts({...goal, progress:{...goal.progress, quality:{lines_skipped:1}}},period,'2026-12-28').actual).toBeNull();
    expect(goalAmounts(goal,period,'2026-12-29').actual).toBeNull();
  });
});
describe('personal report definitions', () => {
  const config = { id:'one', name:'QTD brand sales', slug:'sales-report', period:'qtd', by:'brand', show:'down', filters:{brand:'A & B',secret:'sensitive'} };
  it('validates the saved template against the current allowed catalog and allowlists query fields', () => {
    expect(cleanReports([config], [])).toEqual([]);
    const saved = cleanReports([config,config,{...config,id:'two',slug:'../admin'}], ['sales-report']);
    expect(saved).toHaveLength(1);
    expect(reportHref(saved[0])).toBe('/insights/sales-report?period=qtd&by=brand&show=down&brand=A+%26+B');
    expect(cleanReports([{...config,period:'custom',from:'2026-12-31',to:'2026-01-01'}],['sales-report'])).toEqual([]);
  });
  it('scopes definitions by user, company and role; fails closed on malformed identity', () => {
    const token = (sub:string,company_id:string,role:string) => 'x.'+btoa(JSON.stringify({sub,company_id,role}))+'.x';
    expect(savedReportKey(token('a','x','owner'))).not.toEqual(savedReportKey(token('b','x','owner')));
    expect(savedReportKey(token('a','x','owner'))).not.toEqual(savedReportKey(token('a','y','owner')));
    expect(savedReportKey(token('a','x','owner'))).not.toEqual(savedReportKey(token('a','x','manager')));
    expect(savedReportKey('invalid')).toBeNull();
  });
});
