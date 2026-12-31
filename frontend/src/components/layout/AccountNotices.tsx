import { useEffect, useState } from 'react';
import { Link, useLocation } from 'react-router-dom';
import toast from 'react-hot-toast';
import { api } from '../../lib/api';
import { tl, useT } from '../../lib/i18n';
import { useAuth } from '../../hooks/useAuth';
import { useAccountNoticeStore } from '../../stores/accountNoticeStore';

const BAR = 'flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-amber-300 bg-amber-50 px-4 py-2 text-sm text-amber-950';
const LINK = 'ml-auto font-semibold underline underline-offset-2';

/** Bars across every page: subscription ended, QuickBooks sign-in expired, email not confirmed. */
export function AccountNotices() {
  useT();
  const { role } = useAuth();
  const { pathname } = useLocation();
  const { subscriptionEnded, quickBooksExpired, clear } = useAccountNoticeStore();
  const [unverified, setUnverified] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const owner = role === 'owner';

  // Paying or reconnecting happens in another tab or site; check again on each page.
  useEffect(() => { clear('subscriptionEnded'); clear('quickBooksExpired'); }, [pathname, clear]);

  useEffect(() => {
    if (!owner) return undefined;
    let alive = true;
    Promise.resolve()
      .then(() => api.get<{ email?: string; verified?: boolean }>('/auth/verify-email/status'))
      .then((r) => { if (alive && r?.verified === false && r.email) setUnverified(r.email); })
      .catch(() => { /* unknown is not "unconfirmed" */ });
    return () => { alive = false; };
  }, [owner]);

  const resend = async () => {
    setSending(true);
    try {
      const r = await api.post<{ status: string }>('/auth/verify-email/send', {});
      if (r.status === 'already_verified') setUnverified(null);
      else toast.success(tl('Email sent. Open the link in it.', 'Correo enviado. Abra el enlace que contiene.'));
    } catch (err) {
      toast.error(err instanceof Error && err.message ? err.message : tl('The email could not be sent.', 'No se pudo enviar el correo.'));
    } finally {
      setSending(false);
    }
  };

  return (
    <>
      {subscriptionEnded && (
        <div role="alert" className={BAR}>
          <span>{owner
            ? tl('Your Lion BI plan is not active, so this page cannot load. Choose or renew a plan to continue.', 'Su plan de Lion BI no está activo, por eso esta página no carga. Elija o renueve un plan para continuar.')
            : tl('Your company’s Lion BI plan is not active. Ask the account owner to renew it.', 'El plan de Lion BI de su empresa no está activo. Pida al dueño de la cuenta que lo renueve.')}</span>
          {owner && <Link className={LINK} to="/settings?tab=billing">{tl('Go to Billing', 'Ir a Facturación')}</Link>}
        </div>
      )}
      {quickBooksExpired && (
        <div role="alert" className={BAR}>
          <span>{owner
            ? tl('QuickBooks signed Lion BI out. Reconnect it to see your numbers again.', 'QuickBooks cerró la sesión de Lion BI. Reconéctelo para volver a ver sus números.')
            : tl('QuickBooks signed Lion BI out. Ask the account owner to reconnect it.', 'QuickBooks cerró la sesión de Lion BI. Pida al dueño de la cuenta que lo reconecte.')}</span>
          {owner && <Link className={LINK} to="/settings?tab=integrations">{tl('Reconnect QuickBooks', 'Reconectar QuickBooks')}</Link>}
        </div>
      )}
      {unverified && (
        <div role="status" className={BAR}>
          <span>{tl(`Confirm your email address (${unverified}). You need this to invite your team.`, `Confirme su correo (${unverified}). Lo necesita para invitar a su equipo.`)}</span>
          <button type="button" className={LINK} disabled={sending} onClick={() => void resend()}>
            {sending ? tl('Sending…', 'Enviando…') : tl('Send the email again', 'Enviar el correo de nuevo')}
          </button>
        </div>
      )}
    </>
  );
}
