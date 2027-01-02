/** Looks shared by the order screens. */
export const btn = 'inline-flex min-h-9 items-center justify-center rounded-lg px-4 py-2 text-sm font-semibold shadow-sm transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 disabled:opacity-50 bg-blue-600 text-white hover:bg-blue-700';
export const btnLight = 'inline-flex min-h-9 items-center justify-center rounded-lg px-4 py-2 text-sm font-semibold shadow-sm transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-600 disabled:opacity-50 border border-slate-300 bg-white text-slate-700 hover:bg-slate-50';
export const input = 'rounded-lg border border-slate-300 bg-white px-2 py-1 text-sm text-slate-900';
export const errText = (e: unknown) => (e instanceof Error ? e.message : 'Something went wrong; nothing was changed.');
/** A quantity above zero, with up to four decimals, as order entry accepts it. */
export const isQty = (text: string) => /^\d{1,7}(\.\d{1,4})?$/.test(text.trim()) && Number(text) > 0 && Number(text) <= 1_000_000;
