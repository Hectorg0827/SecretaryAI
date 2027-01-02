import { useEffect, useRef, type ReactNode } from 'react';
import { ChevronRight, X } from 'lucide-react';
import { tl, useT } from '../../lib/i18n';
import { ConnectQuickBooks } from '../ui/ConnectQuickBooks';

export interface Crumb { text: string; open: () => void }

/** The panel that opens over whatever screen is showing. Closing leaves the screen as it was. */
export function SidePanel({ name, shown, crumbs, note, at, onClose, problem, failed, retry, children }: {
  name: string; shown: boolean; crumbs: Crumb[]; note: string;
  /** Changes when another level opens, to start it at its top. */
  at: string;
  onClose: () => void; problem: 'connect' | 'error' | null; failed: string; retry: () => void; children: ReactNode;
}) {
  useT();
  const box = useRef<HTMLDialogElement>(null);
  const scroll = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    if (shown && !el.open) { if (el.showModal) el.showModal(); else el.setAttribute('open', ''); }
    if (!shown && el.open) { if (el.close) el.close(); else el.removeAttribute('open'); }
  }, [shown]);
  useEffect(() => { scroll.current?.scrollTo?.(0, 0); }, [at]);
  const crumb = 'min-h-8 max-w-full truncate rounded text-left';
  return <dialog ref={box} aria-label={name} onCancel={(e) => { e.preventDefault(); onClose(); }}
    onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}
    className="fixed inset-y-0 left-auto right-0 m-0 h-dvh max-h-none w-full max-w-xl border-l border-slate-200 bg-slate-50 p-0 text-slate-900 shadow-2xl backdrop:bg-slate-900/40">
    {shown && <div className="flex h-full flex-col">
      <header className="flex items-start gap-2 border-b border-slate-200 bg-white px-4 py-3">
        <div className="min-w-0 flex-1">
          <nav aria-label={tl('Where you are', 'Dónde está')}><ol className="flex flex-wrap items-center gap-x-1 text-sm">
            {crumbs.map((c, i) => <li key={i} className="flex min-w-0 max-w-full items-center gap-1">
              {i > 0 && <ChevronRight size={14} aria-hidden="true" className="shrink-0 text-slate-400" />}
              {i === crumbs.length - 1 ? <span aria-current="page" className={`${crumb} flex items-center font-semibold`}>{c.text}</span>
                : <button type="button" className={`${crumb} text-blue-700 hover:underline`} onClick={c.open}>{c.text}</button>}
            </li>)}
          </ol></nav>
          <p className="text-xs text-slate-600">{note}</p>
        </div>
        <button type="button" aria-label={tl('Close details', 'Cerrar detalle')} onClick={onClose} className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg hover:bg-slate-100"><X size={20} aria-hidden="true" /></button>
      </header>
      <div ref={scroll} className="flex-1 space-y-4 overflow-y-auto p-4">
        {problem === 'connect' ? <ConnectQuickBooks /> : problem ? <div role="alert" className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">
          {failed}{' '}<button type="button" className="font-semibold underline" onClick={retry}>{tl('Try again', 'Intentar de nuevo')}</button></div> : children}
      </div>
    </div>}
  </dialog>;
}
