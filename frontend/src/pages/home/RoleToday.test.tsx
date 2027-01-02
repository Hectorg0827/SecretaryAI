import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  role: 'owner', get: vi.fn(), post: vi.fn(), summary: vi.fn(), answers: {} as Record<string, unknown>, last: {} as Record<string, unknown>,
}));
vi.mock('../../lib/api', () => ({ api: { get: mocks.get, post: mocks.post, dashboard: { summary: mocks.summary } } }));
vi.mock('../../hooks/useAuth', () => ({
  useAuth: () => ({
    role: mocks.role, canApprove: mocks.role === 'owner', canAccessChat: mocks.role === 'owner' || mocks.role === 'sales_rep',
    hasPermission: (p: string) => mocks.role === 'owner' || p === 'use_team_workspace',
  }),
}));
vi.mock('../../components/chat/ChatInterface', () => ({ ChatInterface: () => null }));

import { readPlace } from '../../lib/dig';
import { readMoney } from '../../lib/money';
import { rangeOf } from '../../lib/period';
import { useLanguageStore } from '../../lib/i18n';
import { writeDeviceCopy } from '../../lib/deviceCopy';
import { LolaHome } from '../LolaHome';
import { homeKind, isValid, localToday } from './figures';

const AT = '2026-12-28T15:00:00Z';
const month = { start: '2026-12-01', end: '2026-12-28', sales: '468200.00', last_year: '432900.00', change_pct: '8.2',
  movers: [{ id: 'c 1', name: 'Bayside', change: '-14800.00' }, { id: 'c2', name: 'Metro', change: '6300.00' }], read_at: AT };
const goal = { id: 'g', title: 'December goal', end: '2026-12-31', currency: 'USD', target: '550000.00', sold: '468200.00', left: '81800.00',
  days_left: 4, at_this_pace: '518400.00', needed_a_day: '20450.00', average_a_day: '17300.00' };
const observed = { state: 'observed', currency: 'USD', read_at: AT };
const receivables = { ...observed, past_due: '84300.00', over_60: '21400.00', customers_late: 2, left_out: 0,
  buckets: { days_1_30: '41600.00', days_31_60: '21300.00', days_61_90: '12800.00', days_91_plus: '8600.00' },
  first: [{ customer_id: 'c1', name: 'Bayside', past_due: '18900.00', over_60: '6200.00', invoices: 3, credit_to_apply: true },
    { customer_id: 'c2', name: 'Metro', past_due: '900.00', over_60: '0.00', invoices: 1, credit_to_apply: false }] };
const payables = { ...observed, due_this_week: '32100.00', due_this_week_count: 9, late: '0.00', late_count: 0, left_out: 0,
  first: [{ bill_id: 'b1', name: 'Castillo', due_date: '2026-12-29', balance: '18400.00', days_late: 0 }] };
const cash = { ...observed, in_bank: '212600.00', lowest: '41200.00', lowest_week_start: '2027-02-02', weeks: 13, threshold: null,
  below_threshold: false, doubtful_left_out: '0.00', partial: false, orders_missing: false };
const tasks = { tasks: [], summary: { open: 0, overdue: 0, due_this_week: 0 } };
const mine = { ...month, state: 'observed', customers: 47, customers_ordered: 38, late_count: 1,
  late: [{ id: 'c1', name: 'Bayside', last_order: '2026-12-05', days_since: 23, usual_days: 14, order_days: 9 }] };

let root: Root;
let node: HTMLDivElement;
const flush = () => act(async () => { for (let i = 0; i < 12; i += 1) await Promise.resolve(); });
async function home(role: string) {
  mocks.role = role;
  await act(async () => { root.render(<MemoryRouter><LolaHome /></MemoryRouter>); });
  await flush();
  return node.textContent ?? '';
}
const asked = () => mocks.get.mock.calls.map(([path]) => String(path)).filter((p) => p.startsWith('/api/home/') && !p.includes('last=true')).map((p) => p.split('?')[0].slice(10)).sort();
const link = (name: string) => [...node.querySelectorAll('a')].find((a) => a.textContent?.includes(name))?.getAttribute('href');
const behind = (name: string) => readMoney(new URL(link(name)!, 'http://x').searchParams.get('money'));

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  vi.clearAllMocks();
  localStorage.clear();
  sessionStorage.clear();
  mocks.answers = { sales: { ...month, goal, goal_status: 'observed' }, receivables, payables, cash,
    margin: { ...observed, margin_pct: '31.24', cost_coverage_pct: '94.0' }, 'my-customers': mine, 'my-payments': { due_soon: 5, past_due: 0, read_at: AT } };
  mocks.last = {};
  localStorage.clear();
  mocks.get.mockImplementation(async (path: string) => {
    if (path.includes('last=true')) {
      const kept = mocks.last[path.slice(10).split('?')[0]];
      if (!kept) throw new Error('No earlier answer');
      return kept;
    }
    if (path.startsWith('/api/home/')) {
      const answer = mocks.answers[path.slice(10).split('?')[0]];
      if (answer instanceof Error) throw answer;
      return answer;
    }
    if (path.startsWith('/api/workspace/tasks')) return tasks;
    if (path === '/api/communications/center/summary') return { open: 0, urgent: 0, overdue: 0 };
    if (path === '/api/sales-ops/contests') return { contests: [] };
    return {};
  });
  mocks.summary.mockResolvedValue({ accounts: null, inventory_alerts: [], inventory_unassessed: null, pending_actions: 0,
    unread_emails: null, generated_at: AT, snapshot_stale: false, cached: true });
  node = document.createElement('div');
  document.body.append(node);
  root = createRoot(node);
});
afterEach(async () => {
  await act(async () => { root.unmount(); useLanguageStore.setState({ lang: 'en' }); });
  node.remove();
});

const choose = async (id: string) => {
  const select = node.querySelector<HTMLSelectElement>('select[aria-label="Period"]')!;
  await act(async () => { select.value = id; select.dispatchEvent(new Event('change', { bubbles: true })); });
  await flush();
  return node.textContent ?? '';
};

describe('the owner picks another period', () => {
  it('changes sales and margin, and says which balances are only about today', async () => {
    await home('owner');
    const [from, to] = rangeOf('last_quarter');
    mocks.answers.sales = { ...month, start: from, end: to, sales: '300.00', last_year: '400.00', change_pct: '-25.0', goal: null, goal_status: 'observed' };
    mocks.get.mockClear();
    const text = await choose('last_quarter');
    expect(asked()).toEqual(['margin', 'sales']); // balances are not read again
    for (const [path] of mocks.get.mock.calls) if (String(path).startsWith('/api/home/')) expect(path).toContain(`start=${from}&end=${to}`);
    expect(text).toContain('Last quarter: $300 in sales, down 25% from a year earlier.');
    expect(text).toContain('Cash in bank (today)');
    expect(text).toContain('Past due to you (today)');
    expect(text).not.toContain('short of your goal');
    const opens = (name: string) => readPlace(new URL(link(name)!, 'http://x').searchParams.get('see'));
    expect(opens('Sales')).toMatchObject({ start: from, end: to, steps: [] });
    expect(behind('Profit margin')).toMatchObject({ view: 'margin', start: from, end: to, steps: [] });
    expect(opens('Bayside')).toMatchObject({ start: from, end: to, steps: [{ kind: 'account' }] });
  });

  it('shows the goal and the money due for a month that has not started, never a sales figure', async () => {
    await home('owner');
    mocks.answers.ahead = { ...observed, start: '2027-01-01', end: '2027-01-31', last_year: '9000.00', last_year_start: '2026-01-01', last_year_end: '2026-01-31',
      customers_due: '700.00', customers_due_count: 2, bills_due: '50.00', bills_due_count: 1, left_out: 4, goal: null, goal_status: 'observed' };
    const text = await choose('next_month');
    for (const part of ['has not started', '$9,000 in sales', 'No goal is set', '$700', 'Open invoices due that month: 2', '$50', 'missing details): 4']) expect(text).toContain(part);
    expect(text).not.toContain('$468,200');
    expect(text).not.toContain('Customers that changed the most');
  });

  it('never shows the earlier period under the new name when the read fails, and keeps the choice', async () => {
    await home('owner');
    mocks.answers.sales = new Error('down');
    expect(await choose('last_month')).not.toContain('$468,200');
    act(() => root.unmount()); root = createRoot(node);
    await home('owner');
    expect(node.querySelector<HTMLSelectElement>('select[aria-label="Period"]')!.value).toBe('last_month');
  });

  it('is not offered where the figures are about now', async () => {
    await home('sales_rep');
    expect(node.querySelector('select[aria-label="Period"]')).toBeNull();
  });
});

describe('role Homes', () => {
  it('tells the owner where the goal is heading, with the numbers that explain it', async () => {
    const text = await home('owner');
    expect(asked()).toEqual(['cash', 'margin', 'receivables', 'sales']);
    expect(text).toContain('At this pace you will finish about $31,600 short of your goal.');
    expect(text).toContain('You need $20,450 a day; the average so far is $17,300.');
    for (const part of ['$468,200', 'Up 8.2% from last year', '31.2%', '$84,300', '$21,400 over 60 days', '$212,600']) expect(text).toContain(part);
    // Both open the details over this screen, for the same dates.
    const see = (name: string) => readPlace(new URLSearchParams(link(name)!.split('?')[1]).get('see'));
    expect(see('Sales this month')).toEqual({ start: '2026-12-01', end: '2026-12-28', steps: [] });
    expect(see('Bayside')).toEqual({ start: '2026-12-01', end: '2026-12-28', steps: [{ kind: 'account', key: 'c 1' }] });
    expect(text).toContain('Bayside owes $18,900 past due');
    expect(text).not.toContain('Metro owes'); // one customer is enough on the owner's list
  });

  it('shows the last figures at once, dated, then the new ones', async () => {
    const fresh = mocks.answers;
    const hold: { go?: (value: unknown) => void } = {};
    mocks.last = { sales: { ...(fresh.sales as object), sales: '111100.00' } };
    mocks.answers = { ...fresh, sales: new Promise((done) => { hold.go = done; }) };
    const text = await home('owner');
    expect(text).toContain('$111,100');
    expect(text).toMatch(/Figures from Dec 28.*Updating…/);
    await act(async () => hold.go!(fresh.sales));
    await flush();
    expect(node.textContent).toContain('$468,200');
    expect(node.textContent).not.toContain('$111,100');
    expect(node.textContent).not.toContain('Updating…');
  });

  it('keeps the last figures, and says so, when the new ones cannot be read', async () => {
    mocks.last = { sales: mocks.answers.sales };
    mocks.answers.sales = new Error('down');
    const text = await home('owner');
    expect(text).toContain('$468,200');
    expect(text).toMatch(/Could not update. Figures from Dec 28/);
    expect(text).toContain('Try again');
    expect(text).not.toContain('Nothing needs you right now.');
  });

  it('drops the last figures when the person may no longer see them', async () => {
    mocks.last = { sales: mocks.answers.sales };
    mocks.answers.sales = Object.assign(new Error('no'), { status: 403 });
    expect(await home('owner')).not.toContain('$468,200');
  });

  it('opens with the copy on the phone of a rep who has no signal', async () => {
    const token = (sub: string) => `x.${btoa(JSON.stringify({ sub, company_id: 'c', role: 'sales_rep' }))}.x`;
    localStorage.setItem('secretary_token', token('rep-1'));
    writeDeviceCopy('my-customers', mine);
    writeDeviceCopy('my-payments', { due_soon: 5, past_due: 0, read_at: AT });
    mocks.answers = { 'my-customers': new Error('offline'), 'my-payments': new Error('offline') };
    const text = await home('sales_rep');
    expect(text).toContain('$468,200');
    expect(text).toContain('customers will be past due within 7 days');
    expect(text).toContain('Could not update.');
  });

  it('keeps the count of late customers on the phone, but never their names', async () => {
    localStorage.setItem('secretary_token', `x.${btoa(JSON.stringify({ sub: 'rep-1', company_id: 'c', role: 'sales_rep' }))}.x`);
    mocks.answers = { 'my-customers': mine, 'my-payments': { due_soon: 5, past_due: 0, read_at: AT } };
    expect(await home('sales_rep')).toContain('Bayside');
    expect(localStorage.getItem('lionbi_rep_day')).toContain('468200.00');
    expect(localStorage.getItem('lionbi_rep_day')).not.toMatch(/Bayside|Metro/);
    await act(async () => { root.render(null); });
    mocks.answers = { 'my-customers': new Error('offline'), 'my-payments': new Error('offline') };
    const text = await home('sales_rep');
    expect(text).toContain('One of your customers is late to reorder.');
    expect(text).not.toContain('None of your customers');
  });

  it('explains a suggestion only when asked, including a credit to use first', async () => {
    await home('owner');
    const why = [...node.querySelectorAll('button')].find((b) => b.textContent === 'Why this?')!;
    expect(node.textContent).not.toContain('credit or payment not yet applied');
    await act(async () => why.click());
    expect(why.getAttribute('aria-expanded')).toBe('true');
    expect(node.textContent).toContain('credit or payment not yet applied');
  });

  it('compares with last year when there is no goal', async () => {
    mocks.answers.sales = { ...month, change_pct: '-3.1', goal: null, goal_status: 'observed' };
    expect(await home('owner')).toContain('December sales are down 3.1% from last year.');
  });

  it('keeps the other numbers when one source is down, and never shows a zero for it', async () => {
    mocks.answers.sales = new Error('down');
    mocks.answers.cash = { state: 'observed' }; // an answer with nothing in it
    const text = await home('owner');
    expect(text).toContain('Some of your numbers could not be read right now.');
    expect(text).toContain('Could not be read');
    expect(text).toContain('$84,300');
    expect(text).not.toContain('$0');
  });

  it('never gives an all-clear while something could not be read', async () => {
    mocks.answers.receivables = { ...receivables, first: [] };
    expect(await home('owner')).toContain('Nothing needs you right now.');
    await act(async () => root.unmount());
    root = createRoot(node);
    mocks.answers.receivables = new Error('down');
    expect(await home('owner')).toContain('this list may be incomplete');
  });

  it('says when purchase orders are missing from the cash forecast, and gives no all-clear', async () => {
    Object.assign(mocks.answers, { cash: { ...cash, partial: true, orders_missing: true }, receivables: { ...receivables, first: [] }, payables: { ...payables, first: [] } });
    expect(await home('finance_controller')).toContain('Open purchase orders could not be read, so they are not subtracted.');
    expect(node.textContent).toContain('this list may be incomplete');
    await act(async () => root.unmount());
    root = createRoot(node);
    const text = await home('owner');
    expect(text).toContain('before purchase orders');
    expect(text).not.toContain('Nothing needs you right now');
    await act(async () => root.unmount());
    root = createRoot(node);
    mocks.answers.cash = { ...cash, partial: true };
    const other = await home('finance_controller');
    expect(other).toContain('Some accounts, invoices or bills could not be used, so it is incomplete.');
    expect(other).not.toContain('purchase orders');
  });

  it('opens each report on the same dates as the figure', async () => {
    await home('owner');
    expect(behind('Profit margin')).toMatchObject({ view: 'margin', start: rangeOf('mtd')[0], end: rangeOf('mtd')[1] });
    expect(behind('Past due to you')).toMatchObject({ view: 'owed', steps: [{ kind: 'show', key: 'late' }] });
    expect(behind('Cash in bank')).toMatchObject({ view: 'cash', steps: [] });
    await act(async () => root.unmount());
    root = createRoot(node);
    await home('sales_rep');
    expect(link('sales this month')).toBe('/sales-desk?tab=scorecards&period=mtd');
  });

  it('gives a rep their own customers, and saves a reminder for the rep only', async () => {
    const text = await home('sales_rep');
    expect(asked()).toEqual(['my-customers', 'my-payments']);
    expect(text).toContain('One of your customers is late to reorder.');
    expect(text).toContain('38 of 47');
    expect(link('Bayside')).toContain('/?see='); // their own customer's sales; the full sales report is not a rep's
    expect(mocks.summary).not.toHaveBeenCalled();
    mocks.post.mockRejectedValueOnce(new Error('down')).mockResolvedValueOnce({ id: 't1' });
    const remind = () => [...node.querySelectorAll<HTMLButtonElement>('.today__steps button.today__button')][0];
    await act(async () => remind().click());
    expect(remind().textContent).toBe('Not saved. Try again');
    await act(async () => remind().click());
    expect(mocks.post).toHaveBeenLastCalledWith('/api/workspace/tasks', expect.objectContaining({ title: 'Call Bayside' }));
    expect(mocks.post.mock.lastCall?.[1]).not.toHaveProperty('assigned_to');
    expect(link('See my tasks')).toBe('/tasks');
  });

  it('shows a rep up or down first, and a payment alert that is only a number', async () => {
    let text = await home('sales_rep');
    const tone = () => node.querySelector('[data-tone]')?.getAttribute('data-tone');
    expect(tone()).toBe('up');                       // no goal yet: compared with last year
    expect(text).toContain('Up $35,300');
    expect(text).toContain('5customers will be past due within 7 days');
    expect(link('will be past due')).toBe('/sales-desk?tab=field&view=due');
    expect(text).not.toContain('already past due');
    expect(link('Plan my day')).toBe('/plan-day');
    const again = async (pace: object) => {
      mocks.answers['my-customers'] = { ...mine, pace: { unit: 'cases', goal: '750', sold: '600', expected: '650', gap: '-50', to_go: '150', days_left: 4, ...pace } };
      await act(async () => root.unmount());
      root = createRoot(node);
      text = await home('sales_rep');
    };
    await again({});
    expect(tone()).toBe('down');
    expect(text).toContain('50 cases behind');
    expect(text).toContain('150 cases more to reach your goal.');
    await again({ gap: '1', to_go: '99' });
    expect(tone()).toBe('up');
    expect(text).toContain('1 case ahead');
    mocks.answers['my-payments'] = new Error('down');
    await again({ to_go: '0' });
    expect(text).toContain('Goal reached!');
    expect(text).toContain('Payments could not be checked right now.');   // never a silent zero
  });

  it('shows a contest only while one is running', async () => {
    const base = mocks.get.getMockImplementation()!;
    mocks.get.mockImplementation(async (path: string) => path === '/api/sales-ops/contests'
      ? { contests: [{ id: 'old', name: 'Old', period_start: '2020-01-01', period_end: '2020-02-01' }, { id: 'now', name: 'Rosé contest', period_start: '2020-01-01', period_end: '2999-01-01' }] }
      : path.endsWith('/now/leaderboard') ? { rows: [{ rep_key: '', rank: 1 }, { rep_key: 'user:me', rank: 2 }], complete: true } : base(path));
    expect(await home('sales_rep')).toContain('Rosé contestPlace 2 of 2');
  });

  it('says plainly when a rep has no customers', async () => {
    mocks.answers['my-customers'] = { state: 'no_customers', read_at: AT };
    expect(await home('sales_rep')).toContain('No customers are assigned to you yet.');
  });

  it.each([
    ['finance_controller', ['cash', 'payables', 'receivables'], 'The lowest cash in the next 13 weeks is $41,200.'],
    ['ar_specialist', ['receivables'], 'Customers owe $84,300 past the due date.'],
    ['ap_specialist', ['payables'], '$32,100 in bills is due in the next 7 days.'],
  ])('asks only for what %s may see', async (role, paths, sentence) => {
    const text = await home(role as string);
    expect(asked()).toEqual(paths);
    expect(text).toContain(sentence);
    expect(text).not.toContain('not yet enabled for this role');
  });

  it('asks for the currency instead of guessing it', async () => {
    mocks.answers = { receivables: { state: 'currency_needed', read_at: AT }, cash: { state: 'currency_needed', read_at: AT }, payables: { state: 'currency_needed', read_at: AT } };
    const text = await home('finance_controller');
    expect(text).toContain('Choose your currency to see amounts.');
    expect(text).not.toContain('$');
  });

  it('hides figures the plan does not include', async () => {
    const no = Object.assign(new Error('plan'), { code: 'plan_upgrade_required' });
    Object.assign(mocks.answers, { receivables: no, cash: no, margin: no });
    const text = await home('owner');
    expect(text).toContain('Sales this month');
    expect(text).not.toContain('Cash in bank');
  });

  it('speaks Spanish', async () => {
    useLanguageStore.setState({ lang: 'es' });
    const text = await home('owner');
    expect(text).toContain('A este ritmo le faltarán unos');
    expect(text).toContain('Qué hacer ahora');
    expect(text).toContain('Lo que Lola encontró');
    expect(text).not.toMatch(/Do next|Why this|Past due|Show more|What Lola/);
  });
});

describe('figure rules', () => {
  it('leaves the other roles on their current Home', () => {
    for (const role of ['viewer', 'warehouse', 'accounting', 'compliance'] as const) expect(homeKind(role as never)).toBeNull();
  });
  it('rejects answers that are not amounts', () => {
    expect(isValid('payables', { ...payables, late: 0 })).toBe(false);
    expect(isValid('sales', { state: 'currency_needed' })).toBe(false);
    expect(isValid('receivables', null)).toBe(false);
  });
  it('uses the date on the viewer’s own clock', () => {
    expect(localToday(new Date(2026, 11, 5, 23, 30))).toBe('2026-12-05');
  });
});
