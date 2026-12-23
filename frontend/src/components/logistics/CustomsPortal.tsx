import React, { useCallback, useEffect, useState } from 'react';
import { api } from '../../lib/api';
import { useAuth } from '../../hooks/useAuth';
import { BUTTON_PRIMARY, BUTTON_SECONDARY, CARD, ErrorNote, Field, INPUT, ORDER_VIEW_ROLES, WarningNote, roleAllowed } from './logisticsShared';

type Status = { connected: boolean; name: string | null; host: string | null };
type Result = { signed_in: boolean; rows: Record<string, string>[] };
const PATH = '/api/logistics/customs-portal';
const BLANK = { name: '', url: '', username: '', password: '' };

/** The owner saves a customs broker portal sign-in; the app signs in and reads its shipment table. */
export function CustomsPortal() {
  const { role } = useAuth();
  const isOwner = role === 'owner';
  const allowed = roleAllowed(role, ORDER_VIEW_ROLES);
  const [status, setStatus] = useState<Status | null>(null);
  const [form, setForm] = useState<typeof BLANK | null>(null);
  const [result, setResult] = useState<Result | null>(null);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState<unknown>(null);

  const load = useCallback(async () => {
    const reply = await api.get<Status>(PATH);
    if (typeof reply?.connected !== 'boolean') throw new Error('The customs portal status is unavailable.');
    setStatus(reply);
  }, []);
  useEffect(() => { if (allowed) load().catch(setError); }, [allowed, load]);

  const act = async (name: string, work: () => Promise<void>) => {
    setBusy(name);
    setError(null);
    setResult(null);
    try { await work(); } catch (reason) { setError(reason); } finally { setBusy(''); }
  };
  const save = (event: React.FormEvent) => {
    event.preventDefault();
    void act('save', async () => { await api.put(PATH, form); setForm(null); await load(); });
  };
  const disconnect = () => {
    if (!window.confirm('Disconnect the customs portal? The saved sign-in will be deleted.')) return;
    void act('remove', async () => { await api.delete(PATH); await load(); });
  };
  const field = (key: keyof typeof BLANK, label: string, help?: string) => (
    <Field label={label} htmlFor={`portal-${key}`} help={help}>
      <input id={`portal-${key}`} required autoComplete="off" className={INPUT}
        type={key === 'password' ? 'password' : 'text'} value={form?.[key] ?? ''}
        onChange={(event) => setForm({ ...(form ?? BLANK), [key]: event.target.value })} />
    </Field>
  );
  if (!allowed) return null;
  const columns = result?.rows.length ? Object.keys(result.rows[0]) : [];

  return <section className={CARD} aria-label="Customs portal">
    <h3 className="font-semibold text-slate-900">Customs portal</h3>
    <p className="text-sm text-slate-600">
      The app signs in to your customs broker’s website and reads the shipment list. It never submits anything there.
    </p>
    {status && <p className="text-sm text-slate-700">
      {status.connected ? `Saved: ${status.name} (${status.host})` : 'Not connected.'}
      {!status.connected && !isOwner && ' The owner can connect it.'}
    </p>}
    {status && !form && <div className="flex flex-wrap gap-2">
      {status.connected && <button type="button" className={BUTTON_PRIMARY} disabled={!!busy}
        onClick={() => void act('check', async () => setResult(await api.post<Result>(`${PATH}/check`, {})))}>
        {busy === 'check' ? 'Reading the portal, up to 90 seconds…' : 'Check portal now'}
      </button>}
      {isOwner && <button type="button" className={BUTTON_SECONDARY} disabled={!!busy} onClick={() => setForm(BLANK)}>
        {status.connected ? 'Change sign-in' : 'Connect'}
      </button>}
      {isOwner && status.connected && <button type="button" className={BUTTON_SECONDARY} disabled={!!busy} onClick={disconnect}>
        Disconnect
      </button>}
    </div>}
    {form && <form onSubmit={save} className="space-y-3" aria-label="Customs portal sign-in">
      {field('name', 'Portal name')}
      {field('url', 'Sign-in page address', 'Starts with https://')}
      {field('username', 'User name')}
      {field('password', 'Password', 'Stored encrypted and never shown again. If you can, use a view-only account.')}
      <div className="flex gap-2">
        <button type="submit" className={BUTTON_PRIMARY} disabled={!!busy}>{busy === 'save' ? 'Saving…' : 'Save'}</button>
        <button type="button" className={BUTTON_SECONDARY} disabled={!!busy} onClick={() => setForm(null)}>Cancel</button>
      </div>
    </form>}
    {error != null && <ErrorNote error={error} fallback="The customs portal is unavailable." />}
    {result && !result.signed_in && <WarningNote>
      The portal did not accept the sign-in. Check the user name and password. Portals that also ask for a code cannot be read.
    </WarningNote>}
    {result?.signed_in && (result.rows.length === 0
      ? <WarningNote>Signed in, but no shipment table was found on the first page. This does not mean you have no shipments.</WarningNote>
      : <div className="overflow-x-auto" role="status">
        <table className="w-full text-left text-sm text-slate-700">
          <thead><tr>{columns.map((name) => <th key={name} className="py-1 pr-4 font-medium">{name}</th>)}</tr></thead>
          <tbody>{result.rows.map((row, index) => <tr key={index} className="border-t border-slate-100">
            {columns.map((name) => <td key={name} className="py-1 pr-4">{row[name] ?? ''}</td>)}
          </tr>)}</tbody>
        </table>
        <p className="mt-2 text-xs text-slate-500">Shown as the portal had it just now. Nothing was saved.</p>
      </div>)}
  </section>;
}
