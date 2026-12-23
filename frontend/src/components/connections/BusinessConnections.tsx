import React, { useCallback, useEffect, useState } from 'react';
import { Check, Loader2 } from 'lucide-react';
import { api } from '../../lib/api';
import { useT, type TranslationKey } from '../../lib/i18n';

type Provider = 'shopify' | 'fedex' | 'ups' | 'dhl';
type Status = Record<Provider, { connected: boolean; shop_domain?: string | null }>;
type FieldName = 'shop_domain' | 'client_id' | 'client_secret' | 'access_token';

const PROVIDERS: Record<Provider, {
  name: string; about: TranslationKey; help: TranslationKey; link: string; fields: [FieldName, TranslationKey][];
}> = {
  shopify: {
    name: 'Shopify', about: 'conn.shopify.about', help: 'conn.shopify.help', link: 'https://dev.shopify.com/dashboard',
    fields: [['shop_domain', 'conn.field.shop'], ['client_id', 'conn.field.clientId'], ['client_secret', 'conn.field.clientSecret']],
  },
  fedex: {
    name: 'FedEx', about: 'conn.carrier.about', help: 'conn.fedex.help', link: 'https://developer.fedex.com',
    fields: [['client_id', 'conn.field.apiKey'], ['client_secret', 'conn.field.secretKey']],
  },
  ups: {
    name: 'UPS', about: 'conn.carrier.about', help: 'conn.ups.help', link: 'https://developer.ups.com',
    fields: [['client_id', 'conn.field.clientId'], ['client_secret', 'conn.field.clientSecret']],
  },
  dhl: {
    name: 'DHL', about: 'conn.carrier.about', help: 'conn.dhl.help', link: 'https://developer.dhl.com',
    fields: [['client_id', 'conn.field.apiKey']],
  },
};
const ORDER = Object.keys(PROVIDERS) as Provider[];
const PATH = '/api/company-connections';
const LIGHT = 'rounded-lg border px-2.5 py-1.5 text-xs font-medium disabled:opacity-50';

function isStatus(value: unknown): value is Status {
  return !!value && typeof value === 'object'
    && ORDER.every((p) => typeof (value as Status)[p]?.connected === 'boolean');
}

function ConnectForm({ provider, onDone, onCancel }: { provider: Provider; onDone: () => void; onCancel: () => void }) {
  const { t } = useT();
  const { name, help, link, fields } = PROVIDERS[provider];
  // Custom apps made in a store before 2026 have one lasting token instead of an ID and secret.
  const [olderApp, setOlderApp] = useState(false);
  const shown: [FieldName, TranslationKey][] = olderApp
    ? [['shop_domain', 'conn.field.shop'], ['access_token', 'conn.field.accessToken']] : fields;
  const [values, setValues] = useState<Partial<Record<FieldName, string>>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      await api.put(`${PATH}/${provider}`, Object.fromEntries(shown.map(([f]) => [f, (values[f] ?? '').trim()])));
      onDone();
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : t('conn.failed'));
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="mt-3 w-full space-y-3 rounded-lg border border-slate-200 bg-slate-50 p-4">
      <p className="text-xs text-slate-600">
        {t(help)}{' '}
        <a href={link} target="_blank" rel="noopener noreferrer" className="font-medium text-blue-700 underline">
          {t('conn.openSite', { name })}
        </a>
      </p>
      {shown.map(([field, label]) => (
        <label key={field} className="block text-xs font-medium text-slate-700">
          {t(label)}
          <input
            required autoComplete="off" spellCheck={false} aria-label={t(label)}
            type={field === 'shop_domain' ? 'text' : 'password'}
            placeholder={field === 'shop_domain' ? 'mystore.myshopify.com' : undefined}
            value={values[field] ?? ''} onChange={(e) => setValues({ ...values, [field]: e.target.value })}
            className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-normal"
          />
        </label>
      ))}
      {provider === 'shopify' && (
        <button type="button" onClick={() => setOlderApp(!olderApp)} className="text-xs text-blue-700 underline">
          {t(olderApp ? 'conn.shopify.useNewer' : 'conn.shopify.useOlder')}
        </button>
      )}
      {error && <p role="alert" className="text-xs text-red-700">{error}</p>}
      <div className="flex gap-2">
        <button type="submit" disabled={busy} className={`${LIGHT} border-blue-600 bg-blue-600 text-white`}>
          {busy ? t('conn.checking') : t('conn.checkAndSave')}
        </button>
        <button type="button" onClick={onCancel} disabled={busy} className={`${LIGHT} border-slate-200 bg-white text-slate-600`}>
          {t('conn.cancel')}
        </button>
      </div>
      <p className="text-xs text-slate-500">{t('conn.keysNote')}</p>
    </form>
  );
}

/** Shopify and parcel carriers: the owner enters their own keys; everyone else sees only the status. */
export function BusinessConnections({ canManage }: { canManage: boolean }) {
  const { t } = useT();
  const [status, setStatus] = useState<Status | null>(null);
  const [failed, setFailed] = useState(false);
  const [open, setOpen] = useState<Provider | null>(null);
  const [notice, setNotice] = useState('');

  const load = useCallback(async () => {
    try {
      const reply = await api.get<unknown>(PATH);
      if (!isStatus(reply)) throw new Error('incomplete');
      setStatus(reply);
      setFailed(false);
    } catch {
      setStatus(null);
      setFailed(true);
    }
  }, []);
  useEffect(() => { void load(); }, [load]);

  const disconnect = async (provider: Provider) => {
    const { name } = PROVIDERS[provider];
    if (!window.confirm(t('conn.confirmDisconnect', { name }))) return;
    try {
      await api.delete(`${PATH}/${provider}`);
      setNotice(t('conn.removed', { name }));
    } catch {
      setNotice(t('conn.failed'));
    }
    await load();
  };

  return (
    <section aria-label={t('conn.title')} className="mt-6 rounded-xl border border-slate-100 bg-white px-5 py-4 shadow-sm">
      <h2 className="text-sm font-semibold text-slate-900">{t('conn.title')}</h2>
      {notice && <p role="status" className="mt-2 text-xs text-slate-700">{notice}</p>}
      {failed ? (
        <p role="alert" className="mt-3 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">{t('conn.unavailable')}</p>
      ) : !status ? (
        <p className="mt-3 flex items-center gap-2 text-xs text-slate-500"><Loader2 size={12} className="animate-spin" /> {t('common.loading')}</p>
      ) : ORDER.map((provider) => {
        const { name, about } = PROVIDERS[provider];
        const { connected, shop_domain } = status[provider];
        return (
          <div key={provider} data-testid={`connection-${provider}`} className="flex flex-wrap items-center gap-3 border-b border-slate-100 py-4 last:border-0">
            <div className="flex-1">
              <div className="text-sm font-medium text-slate-800">{name}</div>
              <div className="mt-0.5 text-xs text-slate-500">{shop_domain || t(about)}</div>
            </div>
            <span className={`flex items-center gap-1 rounded-lg px-2.5 py-1 text-xs font-medium ${connected ? 'bg-emerald-50 text-emerald-700' : 'bg-slate-100 text-slate-600'}`}>
              {connected && <Check size={11} />} {t(connected ? 'conn.connected' : 'conn.notConnected')}
            </span>
            {canManage && (connected ? (
              <button type="button" onClick={() => void disconnect(provider)} className={`${LIGHT} border-red-100 bg-red-50 text-red-600`}>
                {t('conn.disconnect')}
              </button>
            ) : open !== provider && (
              <button type="button" onClick={() => { setOpen(provider); setNotice(''); }} className={`${LIGHT} border-blue-200 bg-blue-50 text-blue-700`}>
                {t('conn.connect')}
              </button>
            ))}
            {open === provider && !connected && (
              <ConnectForm provider={provider} onCancel={() => setOpen(null)}
                onDone={() => { setOpen(null); setNotice(t('conn.saved', { name })); void load(); }} />
            )}
          </div>
        );
      })}
      {!canManage && <p className="mt-2 text-xs text-slate-500">{t('conn.ownerOnly')}</p>}
    </section>
  );
}
