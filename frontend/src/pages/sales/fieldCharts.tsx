import { useState } from 'react';
import { currentLang, localeFor, tl } from '../../lib/i18n';

const ACCENT = '#2457e6';
const compact = (n: number) => n.toLocaleString('en-US', { style: 'currency', currency: 'USD', notation: n >= 10000 ? 'compact' : 'standard', maximumFractionDigits: n >= 10000 ? 1 : 0 });
const whole = (n: number) => n.toLocaleString('en-US', { style: 'currency', currency: 'USD' });

/** A round number at or above the largest value, so the top gridline is easy to read. */
export function niceTop(max: number): number {
  if (!(max > 0)) return 1;
  const unit = 10 ** Math.floor(Math.log10(max));
  return [1, 2, 4, 5, 10].map((n) => n * unit).find((n) => n >= max)!;
}

export type Month = { key: string; total: number };
/** Twelve calendar months ending with today's, added in whole cents. Empty months stay as zero. */
export function byMonth(rows: { invoice_date: string; total_amount: number }[], today: string): Month[] {
  const [y, m] = today.split('-').map(Number);
  const months = Array.from({ length: 12 }, (_, i) => new Date(Date.UTC(y, m - 12 + i, 1)).toISOString().slice(0, 7));
  const cents = new Map(months.map((k) => [k, 0]));
  for (const r of rows) {
    const key = r.invoice_date.slice(0, 7);
    if (cents.has(key)) cents.set(key, cents.get(key)! + Math.round(r.total_amount * 100));
  }
  return months.map((key) => ({ key, total: cents.get(key)! / 100 }));
}

const monthName = (key: string, long = false) =>
  new Date(`${key}-15T12:00:00Z`).toLocaleDateString(localeFor(currentLang()), { timeZone: 'UTC', month: long ? 'long' : 'short', ...(long ? { year: 'numeric' } : {}) });

export function MonthChart({ months, today }: { months: Month[]; today: string }) {
  const [on, show] = useState<number | null>(null);
  const top = niceTop(Math.max(...months.map((m) => m.total)));
  if (!months.some((m) => m.total > 0)) return <p className="py-6 text-center text-sm text-slate-600">{tl('No invoices in the last 12 months.', 'Sin facturas en los últimos 12 meses.')}</p>;
  const label = (m: Month) => `${monthName(m.key, true)}${m.key === today.slice(0, 7) ? tl(' so far', ' hasta hoy') : ''}`;
  return (
    <>
      <div className="@container flex gap-2 overflow-x-auto py-2" onPointerLeave={(event) => { if (event.pointerType === 'mouse') show(null); }}>
        <div aria-hidden="true" className="relative hidden @min-[344px]:block h-44 w-12 shrink-0 text-right text-xs tabular-nums text-slate-600">
          {[1, 0.5, 0].map((f) => <span key={f} className="absolute right-0 -translate-y-1/2" style={{ top: `${(1 - f) * 100}%` }}>{compact(top * f)}</span>)}
        </div>
        <div className="min-w-[288px] flex-1">
          <div className="relative h-44">
            {[0, 50, 100].map((t) => <div key={t} aria-hidden="true" className="absolute inset-x-0 border-t border-slate-200" style={{ top: `${t}%` }} />)}
            <div className="absolute inset-0 flex">
              {months.map((m, i) => (
                <button key={m.key} type="button" aria-label={`${label(m)}: ${whole(m.total)}`} onMouseEnter={() => show(i)} onFocus={() => show(i)} onBlur={() => show(null)} onClick={() => show(i)}
                  className={`relative flex h-full flex-1 items-end justify-center rounded focus-visible:outline-2 focus-visible:outline-blue-600 ${on === i ? 'bg-slate-100' : ''}`}>
                  <span className="block w-3/5 max-w-6 rounded-t" style={{ height: `${(Math.max(0, m.total) / top) * 100}%`, background: ACCENT }} />
                  {on === i && (
                    <span className={`pointer-events-none absolute top-1 z-10 whitespace-nowrap rounded-lg border border-slate-200 bg-white px-3 py-2 text-left text-xs text-slate-700 shadow-md ${i < 4 ? 'left-0' : i > 7 ? 'right-0' : ''}`}>
                      {label(m)}<b className="block text-sm text-slate-900">{whole(m.total)}</b>
                    </span>
                  )}
                </button>
              ))}
            </div>
          </div>
          <div aria-hidden="true" className="mt-1 flex text-xs text-slate-600">
            {months.map((m, i) => <span key={m.key} className={`flex-1 text-center ${i % 2 === 0 ? 'max-sm:invisible' : ''}`}>{monthName(m.key)}</span>)}
          </div>
        </div>
      </div>
      <details className="mt-3 text-sm">
        <summary className="cursor-pointer text-xs font-medium text-blue-700">{tl('Show the numbers', 'Ver los números')}</summary>
        <table className="mt-2 w-full min-w-0! max-w-sm">
          <tbody>{months.map((m) => <tr key={m.key} className="border-t border-slate-100"><th scope="row" className="py-1 text-left font-normal">{label(m)}</th><td className="py-1 text-right tabular-nums">{whole(m.total)}</td></tr>)}</tbody>
        </table>
      </details>
    </>
  );
}

export type Bar = { key: string; label: string; value: number; note?: string; color?: string };
/** Ranked or ordered bars. Every value is printed, and a row can be pressed to open it. */
export function Bars({ rows, onPick, picked, empty }: { rows: Bar[]; onPick?: (key: string) => void; picked?: string; empty: string }) {
  const max = Math.max(0, ...rows.map((r) => r.value));
  if (!rows.length) return <p className="py-6 text-center text-sm text-slate-600">{empty}</p>;
  return (
    <ul className="space-y-1">
      {rows.map((r) => {
        const body = (
          <>
            <span className="flex items-baseline justify-between gap-3 text-sm">
              <span className="min-w-0 truncate font-medium text-slate-900">{r.label}{r.note && <span className="ml-2 font-normal text-slate-600">{r.note}</span>}</span>
              <span className="shrink-0 tabular-nums text-slate-900">{whole(r.value)}</span>
            </span>
            <span aria-hidden="true" className="mt-1.5 block h-2 rounded-r bg-slate-100">
              <span className="block h-2 rounded-r" style={{ width: max > 0 ? `${(Math.max(0, r.value) / max) * 100}%` : 0, background: r.color ?? ACCENT }} />
            </span>
          </>
        );
        return (
          <li key={r.key}>
            {onPick
              ? <button type="button" aria-pressed={picked === undefined ? undefined : picked === r.key} onClick={() => onPick(r.key)}
                className={`block w-full rounded-lg px-2 py-2 text-left transition-colors hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-blue-600 ${picked === r.key ? 'bg-blue-50 ring-1 ring-blue-300' : ''}`}>{body}</button>
              : <div className="px-2 py-2">{body}</div>}
          </li>
        );
      })}
    </ul>
  );
}
