import { useEffect, useState, type FormEvent, type ReactNode } from 'react';
import { Link } from 'react-router-dom';
import { api } from '../lib/api';
import { tl, useT } from '../lib/i18n';
import { LanguageSwitcher } from '../components/i18n/LanguageSwitcher';

function RecoveryShell({ title, children }: { title: string; children: ReactNode }) {
  const { t } = useT();
  return <main className="min-h-screen bg-slate-900 flex items-center justify-center p-4">
    <section className="w-full max-w-md rounded-2xl bg-white p-7 shadow-xl space-y-5">
      <div className="flex justify-end"><LanguageSwitcher signedIn={false} tone="light" /></div>
      <h1 className="text-2xl font-bold">{title}</h1>{children}
      <Link to="/login" className="block text-sm text-blue-700">{t('pw.back')}</Link>
    </section>
  </main>;
}

export function ForgotPassword() {
  const { t } = useT();
  const [email, setEmail] = useState('');
  const [error, setError] = useState('');
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);
  const submit = async (event: FormEvent) => {
    event.preventDefault(); setBusy(true); setError('');
    try {
      await api.post('/auth/forgot-password', { email: email.trim().toLowerCase() });
      setDone(true);
    } catch (error) { setError(error instanceof Error ? error.message : t('pw.recoveryUnavailable')); }
    finally { setBusy(false); }
  };
  return <RecoveryShell title={t('pw.forgotTitle')}>
    <p className="text-sm text-slate-600">{t('pw.forgotNote')}</p>
    {done ? <p role="status" className="text-emerald-700 text-sm">{t('pw.sent')}</p>
      : <form onSubmit={submit} className="space-y-3">
        <label htmlFor="recovery-email" className="block text-sm font-medium">{t('pw.email')}</label>
        <input id="recovery-email" type="email" required maxLength={254} autoComplete="email"
          className="w-full border rounded-lg p-2" value={email} onChange={(e) => setEmail(e.target.value)} />
        <button disabled={busy} className="w-full bg-blue-600 rounded-lg text-white p-2 disabled:opacity-50">{busy ? t('pw.sending') : t('pw.sendLink')}</button>
      </form>}
    {error && <p role="alert" className="text-red-700 text-sm">{error}</p>}
  </RecoveryShell>;
}

export function ResetPassword() {
  const { t } = useT();
  const [token] = useState(() => new URLSearchParams(window.location.hash.slice(1)).get('token') || '');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  useEffect(() => { window.history.replaceState(window.history.state, '', `${window.location.pathname}${window.location.search}`); }, []);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (password !== confirm) { setError(t('pw.mismatch')); return; }
    setBusy(true); setError('');
    try {
      await api.post('/auth/reset-password', { token, new_password: password });
      setDone(true); setPassword(''); setConfirm('');
    } catch (error) { setError(error instanceof Error ? error.message : t('pw.invalidLink')); }
    finally { setBusy(false); }
  };
  return <RecoveryShell title={t('pw.resetTitle')}>
    {!token && <p role="alert" className="text-red-700 text-sm">{t('pw.noToken')} <Link to="/forgot-password" className="underline">{t('pw.requestLink')}</Link>.</p>}
    {done ? <p role="status" className="text-emerald-700 text-sm">{t('pw.changedSignIn')}</p>
      : token && <form onSubmit={submit} className="space-y-3">
        <p className="text-sm text-slate-600">{t('pw.rule')}</p>
        <label htmlFor="reset-password" className="block text-sm font-medium">{t('pw.new')}</label>
        <input id="reset-password" type="password" autoComplete="new-password" required minLength={8}
          className="w-full border rounded-lg p-2" value={password} onChange={(e) => setPassword(e.target.value)} />
        <label htmlFor="reset-confirm" className="block text-sm font-medium">{t('pw.confirm')}</label>
        <input id="reset-confirm" type="password" autoComplete="new-password" required minLength={8}
          className="w-full border rounded-lg p-2" value={confirm} onChange={(e) => setConfirm(e.target.value)} />
        <button disabled={busy} className="w-full bg-blue-600 text-white rounded-lg p-2 disabled:opacity-50">{busy ? t('pw.saving') : t('pw.change')}</button>
      </form>}
    {error && <p role="alert" className="text-red-700 text-sm">{error}</p>}
  </RecoveryShell>;
}

/** Landing page for the "Confirm your email" link. The code after # never reaches the server logs. */
export function VerifyEmail() {
  useT();
  const [token] = useState(() => new URLSearchParams(window.location.hash.slice(1)).get('token') || '');
  const [state, setState] = useState<'ready' | 'busy' | 'done'>('ready');
  const [error, setError] = useState('');
  useEffect(() => { window.history.replaceState(window.history.state, '', `${window.location.pathname}${window.location.search}`); }, []);
  // A button, not an automatic call: email scanners open links and would use it up.
  const confirm = async () => {
    setState('busy'); setError('');
    try {
      await api.post('/auth/verify-email', { token });
      setState('done');
    } catch (reason) {
      setError(reason instanceof Error && reason.message ? reason.message : tl('This link is invalid or expired. Sign in and ask for a new one.', 'Este enlace no es válido o venció. Inicie sesión y pida uno nuevo.'));
      setState('ready');
    }
  };
  return <RecoveryShell title={tl('Confirm your email', 'Confirme su correo')}>
    {!token ? <p role="alert" className="text-red-700 text-sm">{tl('This link is incomplete. Open it again from the email, or sign in and ask for a new one.', 'Este enlace está incompleto. Ábralo de nuevo desde el correo, o inicie sesión y pida uno nuevo.')}</p>
      : state === 'done' ? <p role="status" className="text-emerald-700 text-sm">{tl('Your email address is confirmed. You can go back to Lion BI.', 'Su correo está confirmado. Ya puede volver a Lion BI.')}</p>
      : <button type="button" onClick={() => void confirm()} disabled={state === 'busy'} className="w-full bg-blue-600 rounded-lg text-white p-2 disabled:opacity-50">
        {state === 'busy' ? tl('Confirming…', 'Confirmando…') : tl('Confirm my email', 'Confirmar mi correo')}</button>}
    {error && <p role="alert" className="text-red-700 text-sm">{error}</p>}
  </RecoveryShell>;
}

export function ChangePassword() {
  const { t } = useT();
  const [current, setCurrent] = useState('');
  const [password, setPassword] = useState('');
  const [confirm, setConfirm] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (password !== confirm) { setError(t('pw.mismatch')); return; }
    setBusy(true); setError(''); setNotice('');
    try {
      const result = await api.post<{ status: string; access_token: string }>('/auth/change-password', {
        current_password: current, new_password: password,
      });
      if (result.status !== 'ok' || !result.access_token) throw new Error(t('pw.noSession'));
      localStorage.setItem('secretary_token', result.access_token);
      setNotice(t('pw.changedOthers'));
      setCurrent(''); setPassword(''); setConfirm('');
    } catch (error) { setError(error instanceof Error ? error.message : t('pw.changeFailed')); }
    finally { setBusy(false); }
  };
  return <section className="max-w-xl rounded-xl border border-slate-200 bg-white p-6 space-y-4">
    <h1 className="text-xl font-semibold">{t('pw.accountTitle')}</h1>
    <p className="text-sm text-slate-600">{t('pw.accountBody')}</p>
    <form onSubmit={submit} className="space-y-3">
      <label htmlFor="current-password" className="block text-sm font-medium">{t('pw.current')}</label>
      <input id="current-password" type="password" required autoComplete="current-password"
        className="w-full border rounded-lg p-2" value={current} onChange={(e) => setCurrent(e.target.value)} />
      <label htmlFor="change-password" className="block text-sm font-medium">{t('pw.new')}</label>
      <input id="change-password" type="password" required minLength={8} autoComplete="new-password"
        className="w-full border rounded-lg p-2" value={password} onChange={(e) => setPassword(e.target.value)} />
      <label htmlFor="change-confirm" className="block text-sm font-medium">{t('pw.confirm')}</label>
      <input id="change-confirm" type="password" required minLength={8} autoComplete="new-password"
        className="w-full border rounded-lg p-2" value={confirm} onChange={(e) => setConfirm(e.target.value)} />
      <button disabled={busy} className="rounded-lg bg-blue-600 text-white px-4 py-2 disabled:opacity-50">{busy ? t('pw.updating') : t('pw.change')}</button>
    </form>
    {error && <p role="alert" className="text-red-700 text-sm">{error}</p>}
    {notice && <p role="status" className="text-emerald-700 text-sm">{notice}</p>}
  </section>;
}
