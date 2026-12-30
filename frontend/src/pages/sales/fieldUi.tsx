import type { ButtonHTMLAttributes, ReactNode } from 'react';

const base =
  'inline-flex min-h-10 items-center justify-center gap-2 rounded-lg px-4 py-2 text-sm font-semibold transition-colors ' +
  'focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 disabled:cursor-not-allowed disabled:opacity-50';
const KIND = {
  primary: 'bg-blue-600 text-white shadow-sm hover:bg-blue-700',
  secondary: 'border border-slate-300 bg-white text-slate-800 shadow-sm hover:bg-slate-50',
  quiet: 'text-blue-700 hover:bg-blue-50',
};
export const buttonClass = (kind: keyof typeof KIND = 'secondary') => `${base} ${KIND[kind]}`;
export const field =
  'min-h-10 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 placeholder:text-slate-500 ' +
  'focus-visible:outline-2 focus-visible:outline-blue-600';
export const card = 'rounded-xl border border-slate-200 bg-white p-4 shadow-sm sm:p-5';

export function Button({ kind, className = '', ...rest }: ButtonHTMLAttributes<HTMLButtonElement> & { kind?: keyof typeof KIND }) {
  return <button type="button" {...rest} className={`${buttonClass(kind)} ${className}`} />;
}

const TONE = {
  neutral: 'bg-slate-100 text-slate-700',
  good: 'bg-emerald-50 text-emerald-800',
  warn: 'bg-amber-50 text-amber-900',
  bad: 'bg-red-50 text-red-800',
  info: 'bg-blue-50 text-blue-800',
};
export type Tone = keyof typeof TONE;
export function Pill({ tone = 'neutral', children }: { tone?: Tone; children: ReactNode }) {
  return <span className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-xs font-semibold ${TONE[tone]}`}>{children}</span>;
}

export function Section({ title, note, actions, children }: { title: string; note?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  return (
    <section className={card} aria-label={title}>
      <div className="mb-4 flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h2 className="text-base font-semibold text-slate-900">{title}</h2>
          {note && <p className="mt-0.5 text-xs text-slate-600">{note}</p>}
        </div>
        {actions}
      </div>
      {children}
    </section>
  );
}

export function Tile({ label, value, note, tone, onClick }: { label: string; value: string; note?: string; tone?: Tone; onClick?: () => void }) {
  const body = (
    <>
      <span className="block text-sm text-slate-600">{label}</span>
      <span className="mt-1 block break-words text-xl font-semibold text-slate-900 sm:text-2xl">{value}</span>
      {note && <span className="mt-2 block">{tone ? <Pill tone={tone}>{note}</Pill> : <span className="text-xs text-slate-600">{note}</span>}</span>}
    </>
  );
  return onClick
    ? <button type="button" onClick={onClick} className={`${card} flex min-w-0 flex-col items-start justify-start text-left transition hover:border-blue-300 hover:shadow-md focus-visible:outline-2 focus-visible:outline-blue-600`}>{body}</button>
    : <div className={`${card} min-w-0`}>{body}</div>;
}
