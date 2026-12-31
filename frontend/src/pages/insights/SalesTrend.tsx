import { useEffect, useRef, useState } from 'react';
import { CartesianGrid, Line, LineChart, Tooltip, XAxis, YAxis } from 'recharts';
import { formatCurrency, formatDate, tl, useT, type Lang } from '../../lib/i18n';
import type { TrendPoint } from './salesReport';

const THIS_YEAR = '#2457e6';
const LAST_YEAR = '#64748b';

const whole = (lang: Lang, n: number) => formatCurrency(lang, n, 'USD', { maximumFractionDigits: 0 });

function Key({ color, children }: { color: string; children: string }) {
  return <span className="inline-flex items-center gap-1.5"><span aria-hidden="true" className="h-0.5 w-4 rounded" style={{ background: color }} />{children}</span>;
}

/** Sales over time against the same dates last year. The table below carries every number. */
export function SalesTrend({ unit, points }: { unit: 'week' | 'month'; points: TrendPoint[] }) {
  const { lang } = useT();
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const node = box.current;
    if (!node) return;
    const measure = () => setWidth(node.clientWidth);
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
  if (points.length < 2) return null;

  const name = (start: string, long = false) => (unit === 'month'
    ? formatDate(lang, start, long ? { month: 'long', year: 'numeric' } : { month: 'short' })
    : formatDate(lang, start, { month: 'short', day: 'numeric' }));
  const now = tl('This period', 'Este período');
  const before = tl('Same dates last year', 'Mismas fechas del año pasado');

  return (
    <section aria-label={tl('Sales over time', 'Ventas en el tiempo')} className="rounded-xl border border-slate-200 bg-white p-4">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-600">
        <h2 className="text-sm font-semibold text-slate-900">
          {unit === 'month' ? tl('Sales by month', 'Ventas por mes') : tl('Sales by week', 'Ventas por semana')}
        </h2>
        <span className="flex flex-wrap gap-4"><Key color={THIS_YEAR}>{now}</Key><Key color={LAST_YEAR}>{before}</Key></span>
      </div>
      <div ref={box} style={{ height: 200 }}>
        {width > 0 && <LineChart width={width} height={200} data={points} margin={{ top: 6, right: 16, left: 0, bottom: 0 }}>
          <CartesianGrid stroke="#e2e8f0" vertical={false} />
          <XAxis dataKey="start" tickFormatter={(v: string) => name(v)} tick={{ fontSize: 11, fill: '#475569' }}
            tickLine={false} axisLine={false} minTickGap={16} />
          <YAxis width={52} tick={{ fontSize: 11, fill: '#475569' }} tickLine={false} axisLine={false}
            tickFormatter={(v: number) => formatCurrency(lang, v, 'USD', { notation: 'compact', maximumFractionDigits: 1 })} />
          <Tooltip cursor={{ stroke: '#94a3b8' }} content={({ active, payload }) => {
            const point = payload?.[0]?.payload as TrendPoint | undefined;
            if (!active || !point) return null;
            return <div className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs text-slate-700 shadow-md">
              <div className="mb-1 font-semibold text-slate-900">
                {unit === 'week' && `${tl('Week from', 'Semana del')} `}{name(point.start, true)}
              </div>
              <div className="flex justify-between gap-4"><Key color={THIS_YEAR}>{now}</Key><b>{whole(lang, point.sales)}</b></div>
              <div className="flex justify-between gap-4"><Key color={LAST_YEAR}>{before}</Key><b>{whole(lang, point.prior)}</b></div>
            </div>;
          }} />
          <Line dataKey="prior" type="linear" stroke={LAST_YEAR} strokeWidth={2} dot={false} isAnimationActive={false}
            activeDot={{ r: 4, stroke: '#fff', strokeWidth: 2 }} />
          <Line dataKey="sales" type="linear" stroke={THIS_YEAR} strokeWidth={2} dot={false} isAnimationActive={false}
            activeDot={{ r: 4, stroke: '#fff', strokeWidth: 2 }} />
        </LineChart>}
      </div>
    </section>
  );
}
