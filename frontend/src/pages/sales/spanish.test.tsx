import { MemoryRouter } from 'react-router-dom';
/** Field sales in Spanish: opens every view and looks for English left behind. */
import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { api } from '../../lib/api';
import { useLanguageStore } from '../../lib/i18n';
import { FieldDesk } from './FieldDesk';

const ENGLISH = /\b(the|and|not|your|this|customer|customers|invoice|invoices|late|due|billed|license|units|cases|visit|search|save|open|show|last|counted|price|review|product|products|unknown)\b/i;
const line = { sku: 'LF', name: 'LF', quantity: '2', price: '50', amount: '100', supplier: 'Acme', product: 'Vino', package: '750ml', image: null };
const DESK = {
  accounts: [{ id: 'a', name: 'ABC', mine: true, phone: '1', email: 'a@x.co', balance: 100, rep: 'me', permit: '1', expiry: '2027-01-10', days: 11, license_type: 'X', partial: true,
    products: [{ sku: 'LF', name: 'LF', last: '2026-12-01', previous: 2, ytd: 9, invoice: 'i' }] }],
  invoices: [{ id: 'i', number: '1', customer: 'a', invoice_date: '2026-12-01', due_date: '2026-12-20', total_amount: 100, balance_due: 100, lines: [line], line_items_observed: true }],
  older: [], prospecting_enabled: true, complete: false, today: '2026-12-30', owner: true, sets_goals: true, staff: { me: 'Ana', b: 'Ben' }, paths: {},
};
let root: Root, el: HTMLDivElement;
const flush = async () => { for (let i = 0; i < 6; i += 1) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };
/** What a person reads or hears: text, labels and hints, without the made-up names. */
const said = () => [el.textContent ?? '', ...[...el.querySelectorAll('*')].flatMap((n) => ['aria-label', 'placeholder'].map((a) => n.getAttribute(a) ?? ''))].join(' · ').replace(/NY Open Data/g, '');
const press = async (text: string) => {
  const found = [...el.querySelectorAll('button')].find((b) => b.textContent?.trim().startsWith(text));
  if (!found) throw new Error(`no button ${text}: ${said().slice(0, 400)}`);
  await act(async () => found.click()); await flush();
};
const clean = (where: string) => expect(`${where}: ${said().match(ENGLISH)?.[0] ?? 'ok'}`).toBe(`${where}: ok`);

beforeEach(async () => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  useLanguageStore.setState({ lang: 'es' });
  el = document.body.appendChild(document.createElement('div')); root = createRoot(el);
  vi.spyOn(api, 'get').mockImplementation(async (url: string) => (url === '/api/field/desk' ? DESK
    : url.includes('/catalog/') ? { products: [{ id: 'LF', sku: 'LF', name: 'LF', package: '750ml', units_per_case: 12, case_price: '50', distributor_on_hand: '0' }] }
      : url.includes('/movement/') ? { LF: { latest: { id: 'v', at: '2026-12-20T10:00:00Z', total: 5 }, intervals: 1, weekly_units: 3, days_remaining: 4 } }
        : url.includes('/visit/') ? [{ id: 'v', created_at: '2026-12-20T10:00:00Z', data: { notes: 'Hola', follow_up: 'Llamar', counts: [{ sku: 'LF', shelf_units: 1 }] } }]
          : url.includes('/goals') ? { reps: [{ id: 'me', name: 'Ana', unit: 'cases', amount: 5 }] } : {}) as never);
  await act(async () => { root.render(<MemoryRouter><FieldDesk /></MemoryRouter>); });
  await flush();
});
afterEach(async () => { await act(async () => root.unmount()); el.remove(); useLanguageStore.setState({ lang: 'en' }); vi.restoreAllMocks(); });

it('every view of field sales is in Spanish', async () => {
  clean('Resumen');
  for (const view of ['Clientes', 'Por cobrar', 'Licencias', 'Productos', 'Cerca', 'Prospectos', 'Metas', 'Equipo']) { await press(view); clean(view); }
  await press('Por cobrar'); await press('1–30 días tarde');
  expect(el.textContent).toContain('ABC');
});

it('a whole visit and order is in Spanish', async () => {
  await press('Clientes'); await press('ABC');
  clean('Cliente');
  const match = { customer: { name: 'ABC' }, lines: [{ n: 0, item_name: 'LF', qty: '3', amount: '150' }], problems: [], ready: true, total: '150' };
  const warnings = ['LF: 3 cases potentially backordered; full request retained', 'LF: distributor on-hand unknown; confirm availability'];
  const post = vi.spyOn(api, 'post').mockResolvedValueOnce({ saved: true }).mockResolvedValueOnce({ sent: false, match, warnings, stock: [], route: 'queue' }).mockResolvedValueOnce({ sent: true, match, warnings, stock: [], route: 'queue' });
  await press('Pedir sin contar');
  expect((post.mock.calls[0][1] as { notes: string }).notes).toBe('Order-only visit; no inventory counted.'); // saved wording the server knows
  clean('Pedido');
  await press('Igual al último pedido');
  await press('Revisar pedido');
  clean('Revisar');
  await press('Enviar pedido completo');
  clean('Enviado');
});
