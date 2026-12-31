import React, { useState } from 'react';
import { api } from '../../lib/api';
import { useT } from '../../lib/i18n';
import { BUTTON_PRIMARY, CARD, ErrorNote, INPUT, WarningNote } from './logisticsShared';

type Parcel = {
  tracking_number: string; carrier: string; status: string; description: string;
  estimated_delivery: string; last_location: string;
  events: { timestamp: string; location: string; description: string }[];
};

/** Ask FedEx, UPS or DHL where one parcel is, using the company's own carrier account. */
export function ParcelLookup() {
  const { t } = useT();
  const [number, setNumber] = useState('');
  const [carrier, setCarrier] = useState('');
  const [parcel, setParcel] = useState<Parcel | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);

  const look = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setParcel(null);
    try {
      setParcel(await api.post<Parcel>('/api/company-connections/track',
        { tracking_number: number.trim(), ...(carrier ? { carrier } : {}) }));
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };
  const answered = parcel && parcel.status !== 'credentials_not_configured' && parcel.status !== 'error';

  return (
    <section className={CARD} aria-label={t('parcel.title')}>
      <h2 className="text-base font-semibold text-slate-900">{t('parcel.title')}</h2>
      <form onSubmit={look} className="mt-3 flex flex-wrap items-end gap-2">
        <label className="text-sm text-slate-700">{t('parcel.number')}
          <input required minLength={6} maxLength={60} aria-label={t('parcel.number')} className={INPUT}
            value={number} onChange={(e) => setNumber(e.target.value)} />
        </label>
        <label className="text-sm text-slate-700">{t('parcel.carrier')}
          <select aria-label={t('parcel.carrier')} className={INPUT} value={carrier} onChange={(e) => setCarrier(e.target.value)}>
            <option value="">{t('parcel.auto')}</option>
            <option value="fedex">FedEx</option><option value="ups">UPS</option><option value="dhl">DHL</option>
          </select>
        </label>
        <button type="submit" disabled={busy} className={BUTTON_PRIMARY}>{t(busy ? 'parcel.looking' : 'parcel.look')}</button>
      </form>
      <div className="mt-3 space-y-2" aria-live="polite">
        {error != null && <ErrorNote error={error} fallback={t('parcel.failed')} />}
        {parcel?.status === 'credentials_not_configured' && (
          <WarningNote>{t('parcel.notConnected', { carrier: parcel.carrier.toUpperCase() })}</WarningNote>
        )}
        {parcel?.status === 'error' && <WarningNote>{t('parcel.noAnswer', { carrier: parcel.carrier.toUpperCase() })}</WarningNote>}
        {answered && (
          <div className="text-sm text-slate-700">
            <p className="font-medium">{parcel.carrier.toUpperCase()}: {parcel.description || parcel.status}</p>
            {parcel.last_location && <p>{t('parcel.lastSeen')} {parcel.last_location}</p>}
            {parcel.estimated_delivery && <p>{t('parcel.expected')} {parcel.estimated_delivery}</p>}
            <ul className="mt-2 list-disc pl-5 text-xs">
              {parcel.events.map((ev, i) => (
                <li key={i}>{[ev.timestamp, ev.location, ev.description].filter(Boolean).join(' · ')}</li>
              ))}
            </ul>
          </div>
        )}
      </div>
    </section>
  );
}
