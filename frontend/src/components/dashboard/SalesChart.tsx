import React, { useEffect, useState } from 'react';
import {
  AreaChart, Area, XAxis, YAxis, CartesianGrid, Tooltip,
  ResponsiveContainer,
} from 'recharts';
import { TrendingUp, TrendingDown } from 'lucide-react';
import { api, SalesSummary } from '../../lib/api';
import { verifiedSalesChart } from '../../lib/sourceEvidence';
import { Card, CardHeader } from '../ui/Card';
import { SkeletonCard } from '../ui/Skeleton';
import { formatCurrency, formatDate, formatNumber, useT, type Lang } from '../../lib/i18n';

/** Short money label for chart axes and tiles, in the person's language. Display only. */
export function compactMoney(lang: Lang, n: number): string {
  return formatCurrency(lang, n, 'USD', {
    notation: 'compact', minimumFractionDigits: 0, maximumFractionDigits: 1,
  });
}

interface StatProps { label: string; value: string; trend?: number; }
function MiniStat({ label, value, trend }: StatProps) {
  return (
    <div className="text-center">
      <div className="text-lg font-bold text-slate-900">{value}</div>
      <div className="text-xs text-slate-400 mt-0.5">{label}</div>
      {trend !== undefined && (
        <div className={`flex items-center justify-center gap-0.5 text-xs font-medium mt-0.5 ${trend >= 0 ? 'text-emerald-600' : 'text-red-500'}`}>
          {trend >= 0 ? <TrendingUp size={10} /> : <TrendingDown size={10} />}
          {trend >= 0 ? '+' : ''}{trend.toFixed(0)}%
        </div>
      )}
    </div>
  );
}

const CustomTooltip = ({ active, payload, label }: any) => {
  const { t, lang } = useT();
  if (!active || !payload?.length) return null;
  return (
    <div className="rounded-lg border border-line bg-white px-3 py-2 text-xs text-ink shadow-lg">
      <div className="font-medium mb-1">{label}</div>
      <div className="text-accent-strong">{t('sales.tooltipRevenue', { amount: compactMoney(lang, payload[0]?.value ?? 0) })}</div>
      <div className="text-muted">{t('sales.tooltipOrders', { count: payload[0]?.payload?.order_count ?? 0 })}</div>
    </div>
  );
};

export function SalesChart() {
  const { t, lang } = useT();
  const [data,    setData]    = useState<SalesSummary | null>(null);
  const [days,    setDays]    = useState(30);
  const [loading, setLoading] = useState(true);
  const [error,   setError]   = useState(false);

  useEffect(() => {
    setLoading(true);
    api.dashboard.sales(days)
      .then((response) => {
        const verified = verifiedSalesChart(response);
        if (!verified) throw new Error('Sales chart source evidence is incomplete');
        setData(verified);
        setError(false);
      })
      .catch(() => { setData(null); setError(true); })
      .finally(() => setLoading(false));
  }, [days]);

  if (loading) return <SkeletonCard lines={5} />;
  if (error || !data) return <div className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900" role="alert">
    {t('sales.unavailable')}
  </div>;

  const chartData = (data.chart_data ?? []).map((d) => ({
    ...d,
    dateLabel: formatDate(lang, d.date, { month: 'short', day: 'numeric' }),
  }));

  return (
    <Card>
      <CardHeader
        title={t('sales.title')}
        action={
          <div className="flex rounded-lg border border-slate-200 overflow-hidden text-xs">
            {([7, 30, 90] as const).map((d) => (
              <button
                key={d}
                onClick={() => setDays(d)}
                className={`px-2.5 py-1 font-medium transition-colors ${days === d ? 'bg-blue-600 text-white' : 'text-slate-500 hover:bg-slate-50'}`}
              >
                {t('sales.daysShort', { days: d })}
              </button>
            ))}
          </div>
        }
      />

      {/* Mini stats row */}
      <div className="grid grid-cols-2 sm:grid-cols-4 divide-slate-100 border-b border-slate-100">
        <div className="min-w-0 px-2 py-3 sm:px-3">
          <MiniStat label={t('sales.revenue')} value={compactMoney(lang, data.total_revenue)} trend={data.vs_prior_period_pct} />
        </div>
        <div className="min-w-0 px-2 py-3 sm:px-3">
          <MiniStat label={t('sales.orders')} value={formatNumber(lang, data.order_count)} />
        </div>
        <div className="min-w-0 px-2 py-3 sm:px-3">
          <MiniStat label={t('sales.avgOrder')} value={compactMoney(lang, data.avg_order_value)} />
        </div>
        <div className="min-w-0 px-2 py-3 sm:px-3 text-center">
          <div className="text-sm font-semibold text-slate-900 truncate">{data.top_account || '—'}</div>
          <div className="text-xs text-slate-400 mt-0.5">{t('sales.topAccount')}</div>
        </div>
      </div>

      {/* Chart */}
      <div className="px-4 pt-4 pb-2" style={{ height: 240 }}>
        {chartData.length === 0 ? (
          <div className="flex items-center justify-center h-full text-slate-400 text-sm">
            {t('sales.noData')}
          </div>
        ) : (
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={chartData} margin={{ top: 4, right: 4, left: -20, bottom: 0 }}>
              <defs>
                <linearGradient id="salesGrad" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="5%"  stopColor="#a97722" stopOpacity={0.15} />
                  <stop offset="95%" stopColor="#a97722" stopOpacity={0}    />
                </linearGradient>
              </defs>
              <CartesianGrid strokeDasharray="3 3" stroke="#e4e7ec" vertical={false} />
              <XAxis
                dataKey="dateLabel"
                tick={{ fontSize: 10, fill: '#475467' }}
                tickLine={false}
                axisLine={false}
                interval="preserveStartEnd"
              />
              <YAxis
                tick={{ fontSize: 10, fill: '#475467' }}
                tickFormatter={(v) => compactMoney(lang, v)}
                tickLine={false}
                axisLine={false}
                width={48}
              />
              <Tooltip content={<CustomTooltip />} />
              <Area
                type="monotone"
                dataKey="revenue"
                stroke="#a97722"
                strokeWidth={2}
                fill="url(#salesGrad)"
                dot={false}
                activeDot={{ r: 4, fill: '#2457e6' }}
              />
            </AreaChart>
          </ResponsiveContainer>
        )}
      </div>
    </Card>
  );
}
