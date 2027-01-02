import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { ConnectQuickBooks } from '../components/ui/ConnectQuickBooks';
import { useAuth } from '../hooks/useAuth';
import { api } from '../lib/api';
import { clearViewCache, readViewCache, writeViewCache } from '../lib/viewCache';
import { localeFor, tl, useT } from '../lib/i18n';
import { useMoney } from '../lib/money';
import { isQuickBooksNotConnected } from '../lib/quickbooks';

type Summary = {
  status: 'observed' | 'unavailable' | 'not_assessed';
  headers_examined: number | null;
  open_count: number | null;
  overdue_count: number | null;
  due_date_missing_count: number | null;
  variance_detected: boolean | null;
  note: string;
};
type FinanceWorkspaceData = {
  role: string;
  authorized_scopes: Array<'ar' | 'ap' | 'ledger' | 'pricing'>;
  snapshot_generated_at: string;
  source_quality: 'partial';
  currency_verified: false;
  ledger_reconciled: false;
  sections: Partial<Record<'ar' | 'ap' | 'ledger' | 'pricing', Summary>>;
};
const titles: Record<string, [string, string]> = {
  ar: ['Accounts Receivable', 'Cuentas por cobrar'], ap: ['Accounts Payable', 'Cuentas por pagar'],
  ledger: ['Financial Reporting', 'Informes financieros'], pricing: ['Pricing & Billbacks', 'Precios y bill-backs'],
};


type MoneyScope = 'ar' | 'ap';
type Figures = { currency: string; asOf: string; partial: boolean; rows: Array<[[string, string], string, string]> };
type Read = 'loading' | 'failed' | 'hidden' | 'no-currency' | Figures;

const PATHS: Record<MoneyScope, string> = {
  ar: '/api/finance/planning/ar/collections', ap: '/api/finance/planning/ap',
};
const LINKS: Record<string, { to: string; label: [string, string]; about: [string, string] }> = {
  ar: { to: '/finance/planning?tab=collections', label: ['See who owes you', 'Ver quién le debe'], about: ['', ''] },
  ap: { to: '/finance/planning?tab=ap', label: ['See bills to pay', 'Ver facturas por pagar'], about: ['', ''] },
  ledger: { to: '/finance/planning?tab=cash', label: ['See cash forecast', 'Ver pronóstico de efectivo'],
    about: ['Cash for the next 13 weeks, and results by brand.', 'Efectivo de las próximas 13 semanas y resultados por marca.'] },
  pricing: { to: '/finance/planning?tab=margins', label: ['See margins', 'Ver márgenes'],
    about: ['What you earn by brand, product, customer and rep.', 'Lo que gana por marca, producto, cliente y vendedor.'] },
};

/** Reasons the server gives when a record was left out of the totals. */
const LEFT_OUT = ['bills_skipped_invalid', 'foreign_currency_bills_excluded', 'invoice_rows_skipped', 'foreign_currency_invoices_excluded'];

/** Adds thousands separators to an exact decimal string without float math. */
export function groupDigits(amount: string): string {
  const [whole, cents] = amount.split('.');
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',');
  return cents === undefined ? grouped : `${grouped}.${cents}`;
}

/** Anything missing or malformed is a failed read, never a zero. */
function figuresFrom(scope: MoneyScope, raw: Record<string, unknown>): Read {
  if (raw?.report_status === 'unavailable') return 'no-currency';
  const from = (scope === 'ar' ? raw?.totals : raw) as Record<string, unknown> | undefined;
  const wanted: Array<[[string, string], string]> = scope === 'ar'
    ? [[['Customers owe you', 'Le deben sus clientes'], 'total_open'], [['Late', 'Vencido'], 'total_overdue'],
      [['You can collect now', 'Puede cobrar ahora'], 'total_collectible_overdue']]
    : [[['You owe vendors', 'Usted debe a proveedores'], 'open_total'], [['Late', 'Vencido'], 'overdue_total'],
      [['Due this week', 'Vence esta semana'], 'due_this_week_total']];
  const show: Record<string, string> = { total_open: 'open', open_total: 'open', due_this_week_total: 'week' };
  const rows = wanted.map(([label, key]) => [label, from?.[key], show[key] ?? 'late'] as const)
    // Part of what is late may be in dispute; then this figure is not the list of late invoices.
    .map((row, _i, all) => (row[0][0] === 'You can collect now' && row[1] !== all[1][1] ? [row[0], row[1], ''] as const : row));
  if (typeof raw?.currency !== 'string' || rows.some(([, v]) => typeof v !== 'string')) return 'failed';
  const partial = Array.isArray(raw.exceptions) && raw.exceptions.some((e) => LEFT_OUT.includes(String(e)));
  return { currency: raw.currency, partial, asOf: String(raw.as_of ?? ''), rows: rows as Figures['rows'] };
}

type CachedFinanceState = {
  data: FinanceWorkspaceData | null;
  money: Record<MoneyScope, Read>;
};

export function FinanceWorkspace() {
  const { lang } = useT();
  const { open } = useMoney();
  // Accounting staff may see these totals but not the Finance Planning page.
  const canPlan = useAuth().role !== 'accounting';
  const cached = readViewCache<CachedFinanceState>('finance:workspace');
  const [data, setData] = useState<FinanceWorkspaceData | null>(() => cached?.data ?? null);
  const [checked, setChecked] = useState(() => cached !== null);
  const [money, setMoney] = useState<Record<MoneyScope, Read>>(() => cached?.money ?? { ar: 'loading', ap: 'loading' });
  const [notConnected, setNotConnected] = useState(false);

  useEffect(() => {
    let active = true;
    let nextData: FinanceWorkspaceData | null = null;
    const nextMoney: Record<MoneyScope, Read> = { ar: 'loading', ap: 'loading' };
    const maybePersist = () => {
      if (nextMoney.ar !== 'loading' && nextMoney.ap !== 'loading') {
        const hasAnyUsable = Boolean(nextData)
          || typeof nextMoney.ar === 'object' || nextMoney.ar === 'no-currency'
          || typeof nextMoney.ap === 'object' || nextMoney.ap === 'no-currency';
        if (hasAnyUsable) writeViewCache('finance:workspace', { data: nextData, money: { ...nextMoney } });
        else clearViewCache('finance:workspace');
      }
    };
    const readMoney = (scope: MoneyScope) => {
      api.get<Record<string, unknown>>(PATHS[scope])
        .then((raw) => {
          const parsed = figuresFrom(scope, raw);
          nextMoney[scope] = parsed;
          if (active) {
            setMoney((m) => ({ ...m, [scope]: parsed }));
            maybePersist();
          }
        })
        .catch((e) => {
          if (!active) return;
          if (isQuickBooksNotConnected(e)) setNotConnected(true);
          const denied = (e as { status?: number } | null)?.status === 403;
          const fallback: Read = denied ? 'hidden' : 'failed';
          nextMoney[scope] = fallback;
          setMoney((m) => ({ ...m, [scope]: fallback }));
          maybePersist();
        });
    };
    (async () => {
      // The nightly summary says which departments this person may see. Before
      // the first one exists, ask for both: the server still checks each role.
      let scopes: string[] = ['ar', 'ap'];
      try {
        const result = await api.get<FinanceWorkspaceData>('/api/finance/workspace');
        if (!active) return;
        nextData = result;
        setData(result);
        scopes = result.authorized_scopes;
      } catch (e) {
        if (!active) return;
        setData(null);
        if ((e as { status?: number } | null)?.status === 403) scopes = [];
      }
      setChecked(true);
      (['ar', 'ap'] as const).forEach((scope) => {
        if (scopes.includes(scope)) readMoney(scope);
        else {
          nextMoney[scope] = 'hidden';
          setMoney((m) => ({ ...m, [scope]: 'hidden' }));
        }
      });
      maybePersist();
    })();
    return () => { active = false; };
  }, []);

  const loading = !checked || (!data && (money.ar === 'loading' || money.ap === 'loading'));
  const usable = (r: Read) => typeof r === 'object' || r === 'no-currency';
  const nothing = checked && !loading && !data && !usable(money.ar) && !usable(money.ap);
  const scopes: string[] = data ? data.authorized_scopes : (['ar', 'ap'] as const).filter((s) => money[s] !== 'hidden');

  return <div className="h-full overflow-y-auto bg-canvas p-5 text-ink md:p-8">
    <div className="mx-auto max-w-6xl space-y-7">
      <header>
        <h1 className="text-2xl font-semibold tracking-[-0.035em] text-ink">{tl('Lola · Finance Workspace', 'Lola · Área de finanzas')}</h1>
        <p className="mt-2 text-sm text-muted">{tl('Your money at a glance, read from QuickBooks. You only see the areas your role allows.', 'Su dinero de un vistazo, leído de QuickBooks. Solo ve las áreas que su puesto permite.')}</p>
      </header>
      {notConnected && <ConnectQuickBooks />}
      {loading && !notConnected && <p role="status">{tl('Loading your numbers…', 'Cargando sus números…')}</p>}
      {nothing && !notConnected && <div role="alert" className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-amber-900">
        {tl('Your finance numbers are unavailable right now, or are not part of your role. This does not mean your balances are zero. Please try again in a few minutes.', 'Sus números financieros no están disponibles en este momento, o no son parte de su puesto. No significa que sus saldos sean cero. Intente de nuevo en unos minutos.')}
      </div>}
      {!loading && !nothing && !notConnected && <>
        <div className="grid gap-4 md:grid-cols-2">
          {scopes.map((scope) => {
            const summary = data?.sections[scope as MoneyScope];
            const read = scope === 'ar' || scope === 'ap' ? money[scope] : null;
            const link = LINKS[scope];
            if (!link || (data && !summary)) return null;
            return <section key={scope} className="rounded-2xl border border-line bg-white p-6" aria-label={tl(...titles[scope])}>
              <h2 className="font-semibold text-ink">{tl(...titles[scope])}</h2>
              {read === 'loading' && <p role="status" className="mt-4 text-sm text-muted">{tl('Loading your numbers…', 'Cargando sus números…')}</p>}
              {read === 'failed' && <p role="status" className="mt-4 text-sm text-amber-800">{tl('These amounts could not be read right now. This does not mean they are zero.', 'Estos montos no se pudieron leer en este momento. No significa que sean cero.')}</p>}
              {read === 'no-currency' && <p role="status" className="mt-4 text-sm text-muted">{canPlan
                ? tl('Choose your currency on the next page to see amounts.', 'Elija su moneda en la página siguiente para ver los montos.')
                : tl('Ask the owner to set the company currency to see amounts.', 'Pida al dueño que configure la moneda de la empresa para ver los montos.')}</p>}
              {read && typeof read === 'object' && <>
                <dl className="mt-4 grid grid-cols-2 gap-3 text-sm">
                  {read.rows.map(([label, amount, show]) => <div key={label[0]}><dt className="text-muted">{tl(...label)}</dt>
                    <dd className="text-xl font-semibold text-ink">{canPlan && show ? <button type="button" className="text-left underline decoration-line-strong underline-offset-4 hover:decoration-current"
                      onClick={() => open({ view: scope === 'ar' ? 'owed' : 'bills', steps: [{ kind: 'show', key: show }] })}>{read.currency} {groupDigits(amount)}</button> : <>{read.currency} {groupDigits(amount)}</>}</dd></div>)}
                </dl>
                {read.partial && <p role="status" className="mt-3 text-sm text-amber-800">{tl(
                  'Some records could not be included, so the real amounts may be higher.',
                  'Algunos registros no se pudieron incluir, así que los montos reales pueden ser mayores.')}</p>}
                <p className="mt-3 text-xs text-muted">{tl('As of', 'Al')} {read.asOf} · {tl('from QuickBooks, not reconciled', 'según QuickBooks, sin conciliar')}</p>
              </>}
              {summary?.status === 'observed' && read && <p className="mt-3 text-sm text-muted">{tl(
                `Open invoices: ${summary.open_count} · Late: ${summary.overdue_count} · No due date: ${summary.due_date_missing_count}`,
                `Facturas abiertas: ${summary.open_count} · Vencidas: ${summary.overdue_count} · Sin fecha de vencimiento: ${summary.due_date_missing_count}`)}</p>}
              {summary?.status === 'observed' && scope === 'ledger' && <p className="mt-4 text-sm text-ink">{summary.variance_detected ? tl('Unreconciled variance detected', 'Se detectó una diferencia sin conciliar') : tl('No variance detected in this limited comparison', 'No se detectaron diferencias en esta comparación limitada')}</p>}
              {link.about[0] && <p className="mt-4 text-sm leading-6 text-muted">{tl(...link.about)}</p>}
              {canPlan && <Link to={link.to} className="mt-4 inline-flex min-h-6 items-center text-sm font-semibold underline">{tl(...link.label)}</Link>}
            </section>;
          })}
        </div>
        {data && (data.sections.ar?.status === 'observed' || data.sections.ap?.status === 'observed') && <p className="text-xs text-muted">{tl('Invoice counts from', 'Conteo de facturas del')} {new Date(data.snapshot_generated_at).toLocaleString(localeFor(lang))}</p>}
        <p className="rounded-xl border border-line bg-hover p-4 text-sm leading-6 text-muted">
          {tl('This page only shows information. It cannot pay bills, record payments, change prices or send statements.', 'Esta página solo muestra información. Desde aquí no se registran pagos, no se aprueban facturas, no se cambian precios ni se envían estados de cuenta.')}
        </p>
      </>}
    </div>
  </div>;
}
