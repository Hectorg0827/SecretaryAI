// @vitest-environment happy-dom
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { createMemoryRouter, RouterProvider } from 'react-router-dom';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { ReportStudio } from './ReportStudio';

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }));
vi.mock('../../lib/api', () => ({ api }));
const catalog = { datasets: [{ dataset: 'sales', fields: ['customer','net_sales'], scope: 'customers' }] };
const definition = { dataset: 'sales', group_by: 'customer', columns: ['customer','net_sales'],
  start: '2025-01-01', end: '2025-01-15', chart: 'table' };
const path = '/insights/report-studio';
const link = (input: unknown) => path + '?template=' + encodeURIComponent(JSON.stringify(input));
let root: Root;
let router: ReturnType<typeof createMemoryRouter>;
let host: HTMLDivElement;

beforeEach(() => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  localStorage.setItem('secretary_token', 'fixture');
  host = document.createElement('div');
  document.body.appendChild(host);
  root = createRoot(host);
  api.get.mockImplementation(async (url: string) => url.endsWith('catalog') ? catalog : { reports: [] });
});

afterEach(() => {
  act(() => root.unmount());
  router.dispose();
  host.remove();
  localStorage.removeItem('secretary_token');
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.resetAllMocks();
  vi.unstubAllGlobals();
});

async function openPage(entry: string) {
  router = createMemoryRouter([{ path, element: <ReportStudio /> }], { initialEntries: [entry] });
  await act(async () => { root.render(<RouterProvider router={router} />); });
}

it.each([
  path + '?template=',
  path + '?template=INVALID',
  link(definition) + '&template=second',
  link({ ...definition, dataset: 'payables' }),
  link({ ...definition, columns: ['customer','orders'] }),
  link({ ...definition, end: '2025-02-29' }),
  link({ ...definition, start: ['2025-01-01'] }),
  link({ ...definition, start: '2023-01-01' }),
])('never substitutes the first report for an unavailable template %s', async entry => {
  await openPage(entry);
  expect(host.textContent).toContain('invalid or unavailable');
  expect(host.textContent).not.toContain('Run report');
  expect(api.post).not.toHaveBeenCalled();
  const fresh = host.querySelector<HTMLAnchorElement>('a[href="/insights/report-studio"]')!;
  await act(async () => { fresh.click(); });
  expect(host.textContent).toContain('Build your report');
  expect(api.post).not.toHaveBeenCalled();
});

it('only shares the allowed definition and waits for the recipient to run it', async () => {
  await openPage(link({ ...definition, rows: [['Private', 1000]], name: 'Private', scope: 'company' }));
  const email = new URL(host.querySelector<HTMLAnchorElement>('a[href^="mailto:"]')!.href);
  const shared = new URL(email.searchParams.get('body')!);
  expect(JSON.parse(shared.searchParams.get('template')!)).toEqual(definition);
  expect(api.post).not.toHaveBeenCalled();
  const copy = vi.fn().mockResolvedValue(undefined);
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText: copy } });
  await act(async () => { Array.from(host.querySelectorAll('button')).find(b => b.textContent === 'Share template')!.click(); });
  expect(copy).toHaveBeenCalledWith(shared.href);
  Reflect.deleteProperty(navigator, 'clipboard');
});

it('discards a pending preview when another link opens', async () => {
  await openPage(link(definition));
  let resolve!: (payload: unknown) => void;
  api.post.mockReturnValueOnce(new Promise(done => { resolve = done; }));
  await act(async () => { Array.from(host.querySelectorAll('button')).find(b => b.textContent === 'Run report')!.click(); });
  expect(api.post).toHaveBeenCalledWith('/api/report-studio/preview', definition);
  await act(async () => { await router.navigate(link({ ...definition, dataset: 'payables' })); });
  await act(async () => { resolve({ columns: ['customer'], rows: [['Old customer']] }); });
  expect(host.textContent).toContain('invalid or unavailable');
  expect(host.textContent).not.toContain('Old customer');
});

it('clears saved names and controls after session replacement', async () => {
  api.get.mockResolvedValueOnce(catalog).mockResolvedValueOnce({ reports: [{ id: 'f', name: 'Private', definition }] });
  await openPage(path);
  expect(host.textContent).toContain('Private');
  await act(async () => {
    localStorage.setItem('secretary_token', 'different');
    window.dispatchEvent(new StorageEvent('storage', { key: 'secretary_token' }));
  });
  expect(host.textContent).toContain('Your session changed');
  expect(host.textContent).not.toContain('Private');
  expect(host.textContent).not.toContain('Run report');
});

it.each([['CSV', 'csv'], ['Excel', 'xlsx'], ['PDF', 'pdf']])('suppresses late %s downloads after navigation', async (button, format) => {
  await openPage(link(definition));
  let resolve!: (payload: unknown) => void;
  api.post.mockReturnValueOnce(new Promise(done => { resolve = done; }));
  const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => undefined);
  await act(async () => { Array.from(host.querySelectorAll('button')).find(b => b.textContent === button)!.click(); });
  expect(api.post).toHaveBeenCalledWith('/api/report-studio/export', { definition, format });
  await act(async () => { await router.navigate(path); });
  await act(async () => { resolve({ filename: 'fixture.' + format, mime: 'application/octet-stream', content_base64: 'YWJj' }); });
  expect(click).not.toHaveBeenCalled();
  expect(host.textContent).not.toContain('Download requested');
});

it('removes a visible preview when the access recheck fails', async () => {
  vi.useFakeTimers();
  await openPage(link(definition));
  api.post.mockResolvedValueOnce({
    columns: ['customer','net_sales'], rows: [['Private customer','100.00']],
    access: { dataset: 'sales', revision: 'a'.repeat(64), ttl_ms: 40000 },
  }).mockRejectedValueOnce(new Error('Verification unavailable'));
  await act(async () => { Array.from(host.querySelectorAll('button')).find(b => b.textContent === 'Run report')!.click(); });
  expect(host.textContent).toContain('Private customer');
  await act(async () => { await vi.advanceTimersByTimeAsync(30000); });
  expect(api.post).toHaveBeenLastCalledWith('/api/report-studio/access-status', { dataset: 'sales' });
  expect(host.textContent).not.toContain('Private customer');
  expect(host.textContent).toContain('Access changed');
});
