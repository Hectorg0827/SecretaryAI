import { Link } from 'react-router-dom';
import { useAuth } from '../../hooks/useAuth';
import { useT } from '../../lib/i18n';

/** Shown instead of an error while a company has not connected QuickBooks yet. */
export function ConnectQuickBooks() {
  const { t } = useT();
  const { role } = useAuth();
  const canConnect = role === 'owner' || role === 'manager';
  return (
    <div role="status" className="m-4 rounded-xl border border-blue-200 bg-blue-50 p-4 text-sm text-blue-900">
      <p className="font-semibold">{t('quickbooks.notConnectedTitle')}</p>
      <p className="mt-1">{canConnect ? t('quickbooks.notConnectedBody') : t('quickbooks.askOwner')}</p>
      {canConnect && (
        <Link to="/settings?tab=integrations" className="mt-3 inline-flex min-h-6 items-center font-semibold underline">
          {t('quickbooks.connect')}
        </Link>
      )}
    </div>
  );
}
