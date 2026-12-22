import { useEffect, useState } from 'react';
import { api } from '../lib/api';

type ChannelId = 'push' | 'email' | 'sms' | 'whatsapp' | 'telegram';
type Consent = {
  status: 'pending_verification' | 'active' | 'revoked';
  address: string;
  consented_at: string | null;
  verified_at: string | null;
  revoked_at: string | null;
  revoked_via: string | null;
} | null;
type ChannelState = { channel: ChannelId; available: boolean; provider: string; needs_consent: boolean; consent: Consent };
type Delivery = { id: string; channel: ChannelId; alert_type: string; severity: string; status: string; attempts: number; created_at: string };
type State = {
  preferences: { language: 'en' | 'es'; urgent_channels: ChannelId[]; routine_channels: ChannelId[] };
  channels: ChannelState[];
  recent_deliveries: Delivery[];
};

export const CHANNEL_LABELS: Record<ChannelId, string> = {
  push: 'App notification',
  email: 'Email',
  sms: 'Text message (SMS)',
  whatsapp: 'WhatsApp',
  telegram: 'Telegram',
};

const STATUS_LABELS: Record<string, string> = {
  pending_verification: 'Waiting for your code',
  active: 'On — you agreed and verified',
  revoked: 'Off — you unsubscribed',
};

/** Each signed-in user picks where Lola sends their own alerts. */
export function AlertChannelsSection() {
  const [state, setState] = useState<State | null>(null);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [phoneChannel, setPhoneChannel] = useState<'sms' | 'whatsapp'>('sms');
  const [phone, setPhone] = useState('');
  const [agree, setAgree] = useState(false);
  const [codeSent, setCodeSent] = useState(false);
  const [code, setCode] = useState('');
  const [telegramLink, setTelegramLink] = useState<{ code: string; deep_link: string } | null>(null);

  const reload = async () => setState(await api.get<State>('/api/alert-channels'));
  useEffect(() => { reload().catch(() => setError('Could not load your alert settings.')); }, []);

  const run = async (work: () => Promise<void>, success: string) => {
    setBusy(true); setError(''); setNotice('');
    try { await work(); setNotice(success); await reload(); }
    catch (e) { setError(e instanceof Error ? e.message : 'Something went wrong.'); }
    finally { setBusy(false); }
  };

  if (!state) return <div className="rounded-xl border border-slate-200 bg-white p-5 text-sm">{error || 'Loading…'}</div>;

  const byId = Object.fromEntries(state.channels.map((c) => [c.channel, c])) as Record<ChannelId, ChannelState>;
  // Follow what the server offers: if SMS is off, the only option is WhatsApp.
  const selectedPhoneChannel: 'sms' | 'whatsapp' = byId[phoneChannel]?.available
    ? phoneChannel : (byId.sms?.available ? 'sms' : 'whatsapp');
  const usable = (c: ChannelState) => c.available && (!c.needs_consent || c.consent?.status === 'active');

  const toggle = (list: 'urgent_channels' | 'routine_channels', channel: ChannelId) => {
    const current = state.preferences[list];
    const next = current.includes(channel) ? current.filter((c) => c !== channel) : [...current, channel];
    setState({ ...state, preferences: { ...state.preferences, [list]: next } });
  };

  const save = () => run(async () => { await api.put('/api/alert-channels/preferences', state.preferences); }, 'Alert choices saved.');
  const sendCode = () => run(async () => {
    await api.post('/api/alert-channels/phone/start', { channel: selectedPhoneChannel, phone: phone.trim(), consent: agree });
    setCodeSent(true);
  }, 'We sent you a 6-digit code. It expires in 10 minutes.');
  const verify = () => run(async () => {
    await api.post('/api/alert-channels/phone/verify', { channel: selectedPhoneChannel, code: code.trim() });
    setCodeSent(false); setCode(''); setAgree(false);
  }, 'Phone verified. You can now choose it for alerts.');
  const revoke = (channel: ChannelId) => run(async () => { await api.post(`/api/alert-channels/${channel}/revoke`, {}); }, `${CHANNEL_LABELS[channel]} alerts turned off.`);
  const linkTelegram = () => run(async () => {
    setTelegramLink(await api.post<{ code: string; deep_link: string }>('/api/alert-channels/telegram/link-code', {}));
  }, 'Open the Telegram link below within 15 minutes.');

  const phoneAvailable = byId.sms?.available || byId.whatsapp?.available;

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-5 space-y-6">
      <p className="text-sm text-slate-600">
        Choose where Lola sends <strong>your</strong> alerts. Urgent alerts are things that need you today; routine alerts are updates.
        Alerts only go to you — never to customers. Channels marked “not switched on” need your administrator to turn them on first.
      </p>

      <table className="w-full text-sm">
        <thead><tr className="text-left text-slate-500"><th className="py-1">Channel</th><th>Urgent</th><th>Routine</th><th>Status</th></tr></thead>
        <tbody>
          {state.channels.map((c) => (
            <tr key={c.channel} className="border-t border-slate-100">
              <td className="py-2">{CHANNEL_LABELS[c.channel]}</td>
              {(['urgent_channels', 'routine_channels'] as const).map((list) => (
                <td key={list}>
                  <input type="checkbox" aria-label={`${CHANNEL_LABELS[c.channel]} for ${list === 'urgent_channels' ? 'urgent' : 'routine'} alerts`}
                    checked={state.preferences[list].includes(c.channel)} disabled={busy || !usable(c)}
                    onChange={() => toggle(list, c.channel)} />
                </td>
              ))}
              <td className="text-slate-600">
                {!c.available ? 'Not switched on' : c.consent ? (
                  <span>
                    {STATUS_LABELS[c.consent.status] || c.consent.status}{c.consent.address ? ` (${c.consent.address})` : ''}
                    {c.consent.status === 'active' && (
                      <button type="button" className="ml-2 text-red-700 underline" disabled={busy} onClick={() => revoke(c.channel)}>Turn off</button>
                    )}
                  </span>
                ) : c.needs_consent ? 'Not set up' : 'Ready'}
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      <div className="flex items-center gap-3">
        <label htmlFor="alert-language" className="text-sm font-medium">Alert language</label>
        <select id="alert-language" value={state.preferences.language} className="border rounded-lg px-2 py-1"
          onChange={(e) => setState({ ...state, preferences: { ...state.preferences, language: e.target.value as 'en' | 'es' } })}>
          <option value="en">English</option>
          <option value="es">Español</option>
        </select>
        <button type="button" onClick={save} disabled={busy} className="rounded-lg bg-blue-600 text-white px-4 py-2 disabled:opacity-50">Save alert choices</button>
      </div>

      {phoneAvailable && (
        <div className="space-y-3 border-t border-slate-100 pt-4">
          <h3 className="font-semibold text-slate-800">Add your phone for text or WhatsApp alerts</h3>
          <select aria-label="Phone channel" value={selectedPhoneChannel} onChange={(e) => setPhoneChannel(e.target.value as 'sms' | 'whatsapp')}
            className="border rounded-lg px-2 py-1">
            {byId.sms?.available && <option value="sms">Text message (SMS)</option>}
            {byId.whatsapp?.available && <option value="whatsapp">WhatsApp</option>}
          </select>
          <input id="alert-phone" aria-label="Phone number" placeholder="+1 305 555 0123" value={phone} maxLength={32}
            onChange={(e) => setPhone(e.target.value)} className="w-full border rounded-lg px-3 py-2" />
          <label className="flex gap-2 text-sm">
            <input id="alert-consent" type="checkbox" checked={agree} onChange={(e) => setAgree(e.target.checked)} />
            I agree to receive Lion BI work alerts at this number. Message and data rates may apply. Reply STOP at any time to unsubscribe.
          </label>
          <button type="button" onClick={sendCode} disabled={busy || !agree || phone.trim().length < 8}
            className="rounded-lg bg-blue-600 text-white px-4 py-2 disabled:opacity-50">Send code</button>
          {codeSent && (
            <div className="flex gap-2">
              <input aria-label="Verification code" inputMode="numeric" maxLength={6} value={code}
                onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))} className="border rounded-lg px-3 py-2 w-32" />
              <button type="button" onClick={verify} disabled={busy || code.length !== 6}
                className="rounded-lg bg-emerald-600 text-white px-4 py-2 disabled:opacity-50">Verify</button>
            </div>
          )}
        </div>
      )}

      {byId.telegram?.available && (
        <div className="space-y-2 border-t border-slate-100 pt-4">
          <h3 className="font-semibold text-slate-800">Connect Telegram</h3>
          <button type="button" onClick={linkTelegram} disabled={busy} className="rounded-lg border px-4 py-2">Get Telegram link</button>
          {telegramLink && (
            <p className="text-sm">
              1. Open <a className="text-blue-700 underline" href={telegramLink.deep_link} target="_blank" rel="noreferrer">this Telegram link</a>.
              {' '}2. Press Start. (Or send <code>/start {telegramLink.code}</code> to the bot.)
            </p>
          )}
        </div>
      )}

      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
      {notice && <p role="status" className="text-sm text-emerald-700">{notice}</p>}

      <div className="border-t border-slate-100 pt-4">
        <h3 className="font-semibold text-slate-800">Recent alert deliveries</h3>
        {state.recent_deliveries.length === 0 ? <p className="text-sm text-slate-500">No alerts sent to you yet.</p> : (
          <ul className="text-sm divide-y divide-slate-100">
            {state.recent_deliveries.map((d) => (
              <li key={d.id} className="py-1">{CHANNEL_LABELS[d.channel]} · {d.alert_type} · {d.status}{d.attempts > 1 ? ` after ${d.attempts} tries` : ''}</li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
