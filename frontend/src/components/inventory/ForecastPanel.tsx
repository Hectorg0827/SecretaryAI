import { useCallback, useEffect, useState } from 'react';
import clsx from 'clsx';
import { AlertTriangle, CalendarClock, Info, Loader2, TrendingUp, X } from 'lucide-react';
import { api } from '../../lib/api';
import { currentLang, localeFor, tl, useT } from '../../lib/i18n';

/** Response of GET /api/inventory/{item_id}/forecast (backend/app/api/inventory.py). */
export interface ItemForecast {
  product_name: string;
  current_stock: number;
  projected_stockout_date: string | null;
  recommended_reorder_date: string | null;
  recommended_order_qty: number;
  weekly_sell_history: number[];
  historical_invoice_count: number;
  lead_time_weeks: number;
  lead_time_source: 'product' | 'industry_default';
  data_source: string;
  confidence: 'high' | 'medium' | 'low';
}

const CONFIDENCE_CFG = {
  high:   { label: ['High confidence', 'Confianza alta'], badge: 'bg-emerald-100 text-emerald-700' },
  medium: { label: ['Medium confidence', 'Confianza media'], badge: 'bg-amber-100 text-amber-700' },
  low:    { label: ['Low confidence', 'Confianza baja'], badge: 'bg-orange-100 text-orange-700' },
} as const;

/** Parse a backend calendar date ("YYYY-MM-DD") as a local date. */
function parseDay(value: string | null): Date | null {
  if (!value) return null;
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(value);
  if (!match) return null;
  return new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
}

function formatDay(day: Date): string {
  return day.toLocaleDateString(localeFor(currentLang()), { month: 'short', day: 'numeric', year: 'numeric' });
}

function startOfToday(): Date {
  const now = new Date();
  return new Date(now.getFullYear(), now.getMonth(), now.getDate());
}

function formatUnits(n: number): string {
  return `${Math.round(n).toLocaleString(localeFor(currentLang()))} ${tl('units', 'unidades')}`;
}

/** Average of the last four weeks, the same window the backend forecast uses. */
export function recentWeeklyAverage(history: number[]): number {
  const recent = history.slice(-4);
  return recent.length ? recent.reduce((sum, qty) => sum + qty, 0) / recent.length : 0;
}

function Stat({ label, value, hint, tone = 'default' }: {
  label: string; value: string; hint?: string; tone?: 'default' | 'warn';
}) {
  return (
    <div className={clsx('rounded-xl border px-4 py-3', tone === 'warn' ? 'border-orange-200 bg-orange-50' : 'border-slate-200 bg-white')}>
      <div className="text-xs font-medium text-slate-500">{label}</div>
      <div className={clsx('text-base font-semibold mt-0.5', tone === 'warn' ? 'text-orange-700' : 'text-slate-900')}>{value}</div>
      {hint && <div className="text-xs text-slate-500 mt-0.5">{hint}</div>}
    </div>
  );
}

function SalesHistoryBars({ history }: { history: number[] }) {
  const max = Math.max(...history, 0);
  return (
    <div>
      <div className="text-xs font-medium text-slate-500 mb-2">{tl('Units sold per week, last 12 weeks (oldest on the left)', 'Unidades vendidas por semana, últimas 12 semanas (la más antigua a la izquierda)')}</div>
      <div className="flex items-end gap-1 h-20" aria-hidden="true">
        {history.map((qty, i) => (
          <div
            key={i}
            title={formatUnits(qty)}
            className={clsx('flex-1 rounded-t', qty > 0 ? 'bg-blue-400' : 'bg-slate-200')}
            style={{ height: `${max > 0 ? Math.max(4, (qty / max) * 100) : 4}%` }}
          />
        ))}
      </div>
    </div>
  );
}

function ForecastBody({ forecast }: { forecast: ItemForecast }) {
  const history = forecast.weekly_sell_history ?? [];
  const leadTime = forecast.lead_time_source === 'product'
    ? tl(`${forecast.lead_time_weeks} weeks (from this product's settings)`, `${forecast.lead_time_weeks} semanas (según la configuración de este producto)`)
    : tl(`${forecast.lead_time_weeks} weeks (typical default — no lead time is set for this product)`, `${forecast.lead_time_weeks} semanas (valor típico; este producto no tiene tiempo de entrega configurado)`);

  if (history.length === 0) {
    return (
      <div className="space-y-4">
        <div role="status" className="flex gap-2 items-start rounded-lg border border-amber-200 bg-amber-50 px-3 py-2.5 text-sm text-amber-800">
          <Info size={16} className="mt-0.5 flex-shrink-0" />
          <div>
            <div className="font-semibold">{tl('Not enough sales history to forecast', 'No hay suficiente historial de ventas para pronosticar')}</div>
            <div className="mt-0.5">
              {tl('We found no QuickBooks invoices for this product in the last 12 weeks, so no run-out date, reorder date or order quantity is suggested.', 'No encontramos facturas de QuickBooks para este producto en las últimas 12 semanas, así que no se sugiere fecha de agotamiento, fecha de pedido ni cantidad.')}
            </div>
          </div>
        </div>
        <div className="grid grid-cols-2 gap-3">
          <Stat label={tl('In stock now', 'En existencia')} value={formatUnits(forecast.current_stock)} />
          <Stat label={tl('Lead time', 'Tiempo de entrega')} value={tl(`${forecast.lead_time_weeks} weeks`, `${forecast.lead_time_weeks} semanas`)} hint={leadTime} />
        </div>
      </div>
    );
  }

  const today = startOfToday();
  const stockout = parseDay(forecast.projected_stockout_date);
  const reorder = parseDay(forecast.recommended_reorder_date);
  const reorderOverdue = reorder !== null && reorder <= today;
  const soldTotal = history.reduce((sum, qty) => sum + qty, 0);
  const weeksWithSales = history.filter((qty) => qty > 0).length;
  const confidence = CONFIDENCE_CFG[forecast.confidence] ?? CONFIDENCE_CFG.low;

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
        <span className={clsx('font-semibold px-2 py-1 rounded-lg', confidence.badge)}>{tl(confidence.label[0], confidence.label[1])}</span>
        <span>
          {tl(
            `Based on ${forecast.historical_invoice_count} QuickBooks invoice${forecast.historical_invoice_count === 1 ? '' : 's'} with sales in ${weeksWithSales} of the last 12 weeks.`,
            `Basado en ${forecast.historical_invoice_count} factura${forecast.historical_invoice_count === 1 ? '' : 's'} de QuickBooks con ventas en ${weeksWithSales} de las últimas 12 semanas.`,
          )}
        </span>
      </div>

      {forecast.confidence === 'low' && (
        <div role="note" className="flex gap-2 items-start rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
          <AlertTriangle size={14} className="mt-0.5 flex-shrink-0" />
          <span>{tl('Limited sales history (fewer than 4 weeks with sales). Treat these numbers as a rough estimate.', 'Historial de ventas limitado (menos de 4 semanas con ventas). Tome estos números como una estimación aproximada.')}</span>
        </div>
      )}

      {reorder ? (
        <div className={clsx(
          'flex gap-3 items-start rounded-xl border px-4 py-3',
          reorderOverdue ? 'border-red-200 bg-red-50' : 'border-blue-200 bg-blue-50',
        )}>
          <CalendarClock size={18} className={clsx('mt-0.5 flex-shrink-0', reorderOverdue ? 'text-red-600' : 'text-blue-600')} />
          <div>
            <div className="text-xs font-medium text-slate-600">{tl('Recommended reorder date', 'Fecha recomendada para pedir')}</div>
            <div className={clsx('text-lg font-bold', reorderOverdue ? 'text-red-700' : 'text-slate-900')}>
              {reorderOverdue ? tl('Reorder now', 'Pida ahora') : formatDay(reorder)}
            </div>
            {reorderOverdue && (
              <div className="text-xs text-red-700">{tl(`The recommended date (${formatDay(reorder)}) has already passed.`, `La fecha recomendada (${formatDay(reorder)}) ya pasó.`)}</div>
            )}
          </div>
        </div>
      ) : (
        <div role="status" className="rounded-xl border border-slate-200 bg-slate-50 px-4 py-3 text-sm text-slate-600">
          {tl('No reorder date suggested: there were no sales of this product in the last 4 weeks, so we can\'t project when it will run out.', 'No se sugiere fecha de pedido: este producto no tuvo ventas en las últimas 4 semanas, así que no se puede calcular cuándo se agotará.')}
        </div>
      )}

      <div className="grid grid-cols-2 gap-3">
        <Stat label={tl('In stock now', 'En existencia')} value={formatUnits(forecast.current_stock)} />
        <Stat
          label={tl('Projected to run out', 'Se agotaría')}
          value={stockout ? formatDay(stockout) : tl('Not projected', 'Sin proyección')}
          tone={stockout && stockout <= today ? 'warn' : 'default'}
        />
        <Stat
          label={tl('Suggested order quantity', 'Cantidad sugerida')}
          value={forecast.recommended_order_qty > 0 ? formatUnits(forecast.recommended_order_qty) : '—'}
          hint={forecast.recommended_order_qty > 0 ? tl('About 8 weeks of stock at the recent sales rate', 'Unas 8 semanas de existencias al ritmo de venta reciente') : undefined}
        />
        <Stat
          label={tl('Average weekly sales', 'Promedio de ventas por semana')}
          value={formatUnits(recentWeeklyAverage(history))}
          hint={tl(`Last 4 weeks · ${formatUnits(soldTotal)} sold in 12 weeks`, `Últimas 4 semanas · ${formatUnits(soldTotal)} vendidas en 12 semanas`)}
        />
      </div>

      <div className="text-xs text-slate-500">{tl('Lead time used', 'Tiempo de entrega usado')}: {leadTime}</div>

      <SalesHistoryBars history={history} />
    </div>
  );
}

export function ForecastPanel({ itemId, productName, onClose }: {
  itemId: string; productName: string; onClose: () => void;
}) {
  useT();
  const [forecast, setForecast] = useState<ItemForecast | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(() => {
    setLoading(true);
    setError(null);
    api.get<ItemForecast>(`/api/inventory/${encodeURIComponent(itemId)}/forecast`)
      .then((result) => setForecast(result))
      .catch((err: unknown) => {
        setForecast(null);
        setError(err instanceof Error ? err.message : tl('The forecast is unavailable right now.', 'El pronóstico no está disponible en este momento.'));
      })
      .finally(() => setLoading(false));
  }, [itemId]);

  useEffect(() => { load(); }, [load]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4" onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label={tl(`Demand forecast for ${productName}`, `Pronóstico de demanda de ${productName}`)}
        className="w-full max-w-xl max-h-[90vh] overflow-auto rounded-xl border border-slate-200 bg-white shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3 border-b border-slate-100 px-5 py-4">
          <div className="flex items-start gap-2">
            <TrendingUp size={18} className="mt-0.5 text-blue-600" />
            <div>
              <h2 className="text-base font-bold text-slate-900">{tl('Demand forecast', 'Pronóstico de demanda')}</h2>
              <p className="text-sm text-slate-500">{forecast?.product_name || productName}</p>
            </div>
          </div>
          <button type="button" onClick={onClose} aria-label={tl('Close forecast', 'Cerrar pronóstico')} className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600">
            <X size={16} />
          </button>
        </div>

        <div className="px-5 py-4 space-y-4">
          {loading ? (
            <div className="flex items-center gap-2 text-sm text-slate-500" role="status">
              <Loader2 size={16} className="animate-spin" /> {tl('Loading forecast…', 'Cargando pronóstico…')}
            </div>
          ) : error ? (
            <div role="alert" className="flex gap-2 items-start rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">
              <AlertTriangle size={16} className="mt-0.5 flex-shrink-0" />
              <div className="space-y-1">
                <div>{tl('No forecast was made', 'No se hizo un pronóstico')}: {error}</div>
                <div className="text-xs">
                  {tl('This usually means QuickBooks sales history couldn\'t be read right now. Nothing has been estimated.', 'Normalmente significa que no se pudo leer el historial de ventas de QuickBooks. No se estimó nada.')}
                </div>
                <button type="button" onClick={load} className="text-xs font-semibold underline">{tl('Try again', 'Intentar de nuevo')}</button>
              </div>
            </div>
          ) : forecast ? (
            <ForecastBody forecast={forecast} />
          ) : null}

          <p className="text-xs text-slate-400">
            {tl('Forecast only, from QuickBooks invoices in the last 12 weeks. Nothing is ordered or changed.', 'Solo un pronóstico, con facturas de QuickBooks de las últimas 12 semanas. No se pide ni se cambia nada.')}
          </p>
        </div>
      </div>
    </div>
  );
}
