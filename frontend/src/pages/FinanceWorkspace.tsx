import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { localeFor, tl, useT } from '../lib/i18n';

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

export function FinanceWorkspace() {
  const { lang } = useT();
  const [data, setData] = useState<FinanceWorkspaceData | null>(null);
  const [error, setError] = useState(false);
  useEffect(() => {
    let active = true;
    api.get<FinanceWorkspaceData>('/api/finance/workspace')
      .then((result) => { if (active) setData(result); })
      .catch(() => { if (active) setError(true); });
    return () => { active = false; };
  }, []);

  return <div className="h-full overflow-y-auto bg-[#0e1527] p-5 text-[#eff0fa] md:p-8">
    <div className="mx-auto max-w-6xl space-y-7">
      <header>
        <h1 className="text-3xl font-semibold tracking-[-0.035em] text-[#f5f2ff]">{tl('Lola · Finance Workspace', 'Lola · Área de finanzas')}</h1>
        <p className="mt-2 text-sm text-[#a9b7cf]">{tl('Secure, department-scoped financial intelligence · Read-only.', 'Información financiera segura por departamento · Solo lectura.')}</p>
        <a href="/finance/planning" className="mt-3 inline-block text-sm text-[#e9c787] underline">{tl('Open finance planning (bills, cash forecast, margins, brand P&L)', 'Abrir planificación financiera (facturas, efectivo, márgenes, resultados por marca)')}</a>
      </header>
      {error && <div role="alert" className="rounded-xl border border-[#916a37] bg-[#3a2a24] p-4 text-[#fce7c2]">
        {tl('Finance evidence is unavailable or your current access could not be verified. No zero balances are implied.', 'La información financiera no está disponible o no se pudo verificar su acceso. No significa que los saldos sean cero.')}
      </div>}
      {!error && !data && <p role="status">{tl('Checking your authorized finance summaries…', 'Revisando sus resúmenes financieros…')}</p>}
      {data && <>
        <p className="text-xs text-[#a6b4cf]">{tl('Snapshot', 'Datos del')} {new Date(data.snapshot_generated_at).toLocaleString(localeFor(lang))} · {tl('Evidence is partial; currency and ledger reconciliation are not certified.', 'La información es parcial; la moneda y la conciliación contable no están certificadas.')}</p>
        <div className="grid gap-4 md:grid-cols-2">
          {data.authorized_scopes.map((scope) => {
            const summary = data.sections[scope];
            if (!summary) return null;
            return <section key={scope} className="rounded-2xl border border-[#3d4a68] bg-[linear-gradient(150deg,#1c2740,#131c30)] p-6 shadow-[0_12px_40px_rgba(0,0,0,.18)]" aria-label={tl(...titles[scope])}>
              <div className="flex items-center justify-between gap-3">
                <h2 className="font-semibold text-[#f3e7d1]">{tl(...titles[scope])}</h2>
                <span className="rounded-full border border-[#4b5973] bg-[#25324c] px-3 py-1 text-xs font-medium text-[#cbd5e9]">{summary.status === 'observed' ? tl('observed', 'leído') : summary.status === 'unavailable' ? tl('unavailable', 'no disponible') : tl('not assessed', 'sin evaluar')}</span>
              </div>
              {summary.status === 'observed' && (scope === 'ar' || scope === 'ap') && <dl className="mt-4 grid grid-cols-2 gap-3 text-sm">
                <div><dt className="text-[#a7b6cf]">{tl('Open', 'Abiertas')}</dt><dd className="text-xl font-semibold text-white">{summary.open_count}</dd></div>
                <div><dt className="text-[#a7b6cf]">{tl('Overdue', 'Vencidas')}</dt><dd className="text-xl font-semibold text-white">{summary.overdue_count}</dd></div>
                <div><dt className="text-[#a7b6cf]">{tl('Missing due date', 'Sin fecha de vencimiento')}</dt><dd className="text-xl font-semibold text-white">{summary.due_date_missing_count}</dd></div>
                <div><dt className="text-[#a7b6cf]">{tl('Examined', 'Revisadas')}</dt><dd className="text-xl font-semibold text-white">{summary.headers_examined}</dd></div>
              </dl>}
              {summary.status === 'observed' && scope === 'ledger' && <p className="mt-4 text-sm text-[#d3deef]">{summary.variance_detected ? tl('Unreconciled variance detected', 'Se detectó una diferencia sin conciliar') : tl('No variance detected in this limited comparison', 'No se detectaron diferencias en esta comparación limitada')}</p>}
              <p className="mt-4 text-sm leading-6 text-[#aab9d1]">{summary.note}</p>
            </section>;
          })}
        </div>
        <p className="rounded-xl border border-[#806341] bg-[#302b2b] p-4 text-sm leading-6 text-[#f4d9ae]">
          {tl('This workspace cannot post payments, approve bills, change prices or send customer statements. Those workflows require separate controls and acceptance tests.', 'Desde aquí no se registran pagos, no se aprueban facturas, no se cambian precios ni se envían estados de cuenta.')}
        </p>
      </>}
    </div>
  </div>;
}
