import React, { useState } from 'react';
import { api } from '../../lib/api';
import { safeExternalHref } from '../../lib/safeUrl';
import { useAuth } from '../../hooks/useAuth';
import { tl } from '../../lib/i18n';

type Made = { url: string; rows: number };
const LISTS = [['inventory', 'Export inventory', 'Exportar inventario'], ['customers', 'Export customers', 'Exportar clientes']] as const;

/** Makes a new Google Sheet with a full list, in the company's connected Google account. */
export function GoogleSheetsExport() {
  const { role } = useAuth();
  const [busy, setBusy] = useState('');
  const [made, setMade] = useState<Made | null>(null);
  const [error, setError] = useState('');
  if (!['owner', 'manager', 'back_office'].includes(role ?? '')) return null;

  const run = async (list: string) => {
    setBusy(list);
    setMade(null);
    setError('');
    try {
      setMade(await api.post<Made>('/api/google-sheets/export', { list }));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : tl('The export did not work. Try again.', 'La exportación no funcionó. Inténtelo de nuevo.'));
    } finally {
      setBusy('');
    }
  };
  const href = made ? safeExternalHref(made.url) : undefined;

  return <div className="flex flex-wrap items-center gap-2 pb-4 text-sm" aria-label={tl('Export to Google Sheets', 'Exportar a Google Sheets')} role="group">
    {LISTS.map(([list, en, es]) => (
      <button key={list} type="button" disabled={!!busy} onClick={() => void run(list)}
        className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50">
        {busy === list ? tl('Exporting…', 'Exportando…') : tl(en, es)}
      </button>
    ))}
    {made && href && <span role="status" className="text-slate-600">
      {made.rows} {tl('rows exported.', 'filas exportadas.')} <a className="text-blue-600 underline" href={href} target="_blank" rel="noopener noreferrer">{tl('Open the sheet', 'Abrir la hoja')}</a>
    </span>}
    {error && <span role="alert" className="text-red-700">{error}</span>}
  </div>;
}
