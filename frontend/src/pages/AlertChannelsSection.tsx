import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { tl, useT } from '../lib/i18n';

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

const CHANNEL_NAMES: Record<ChannelId, [string, string]> = {
  push: ['App notification', 'Notificación de la app'],
  email: ['Email', 'Correo'],
  sms: [tl('Text message (SMS)', 'Mensaje de texto (SMS)'), 'Mensaje de texto (SMS)'],
  whatsapp: ['WhatsApp', 'WhatsApp'],
  telegram: ['Telegram', 'Telegram'],
};

const channelLabel = (id: ChannelId) => tl(...CHANNEL_NAMES[id]);

const STATUS_LABELS: Record<string, [string, string]> = {
  pending_verification: ['Waiting for your code', 'Esperando su código'],
  active: ['On — you agreed and verified', 'Activo: usted aceptó y verificó'],
  revoked: ['Off — you unsubscribed', 'Apagado: usted canceló'],
};

/** Each signed-in user picks where Lola sends their own alerts. */
export function AlertChannelsSection() {
  useT();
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
  useEffect(() => { reload().catch(() => setError(tl('Could not load your alert settings.', 'No se pudo cargar su configuración de alertas.'))); }, []);

  const run = async (work: () => Promise<void>, success: string) => {
    setBusy(true); setError(''); setNotice('');
    try { await work(); setNotice(success); await reload(); }
    catch (e) { setError(e instanceof Error ? e.message : tl('Something went wrong.', 'Algo salió mal.')); }
    finally { setBusy(false); }
  };

  if (!state) return <div className="rounded-xl border border-slate-200 bg-white p-5 text-sm">{error || tl('Loading…', 'Cargando…')}</div>;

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

  const save = () => run(async () => { await api.put('/api/alert-channels/preferences', state.preferences); }, tl('Alert choices saved.', 'Preferencias de alertas guardadas.'));
  const sendCode = () => run(async () => {
    await api.post('/api/alert-channels/phone/start', { channel: selectedPhoneChannel, phone: phone.trim(), consent: agree });
    setCodeSent(true);
  }, tl('We sent you a 6-digit code. It expires in 10 minutes.', 'Le enviamos un código de 6 dígitos. Vence en 10 minutos.'));
  const verify = () => run(async () => {
    await api.post('/api/alert-channels/phone/verify', { channel: selectedPhoneChannel, code: code.trim() });
    setCodeSent(false); setCode(''); setAgree(false);
  }, tl('Phone verified. You can now choose it for alerts.', 'Teléfono verificado. Ya puede elegirlo para sus alertas.'));
  const revoke = (channel: ChannelId) => run(async () => { await api.post(`/api/alert-channels/${channel}/revoke`, {}); }, tl(`${channelLabel(channel)} alerts turned off.`, `Alertas por ${channelLabel(channel)} apagadas.`));
  const linkTelegram = () => run(async () => {
    setTelegramLink(await api.post<{ code: string; deep_link: string }>('/api/alert-channels/telegram/link-code', {}));
  }, tl('Open the Telegram link below within 15 minutes.', 'Abra el enlace de Telegram de abajo en los próximos 15 minutos.'));

  const phoneAvailable = byId.sms?.available || byId.whatsapp?.available;

  return (
    <div className="rounded-xl border border-slate-200 bg-white p-5 space-y-6">
      <p className="text-sm text-slate-600">
        {tl('Choose where Lola sends your alerts. Urgent alerts are things that need you today; routine alerts are updates. Alerts only go to you — never to customers. Channels marked “not switched on” need your administrator to turn them on first.',
          'Elija dónde le envía Lola sus alertas. Las urgentes son cosas que requieren su atención hoy; las de rutina son novedades. Las alertas solo le llegan a usted, nunca a los clientes. Los canales marcados “No activado” primero los tiene que encender su administrador.')}
      </p>

      <table className="w-full text-sm">
        <thead><tr className="text-left text-slate-500"><th className="py-1">{tl('Channel', 'Canal')}</th><th>{tl('Urgent', 'Urgentes')}</th><th>{tl('Routine', 'De rutina')}</th><th>{tl('Status', 'Estado')}</th></tr></thead>
        <tbody>
          {state.channels.map((c) => (
            <tr key={c.channel} className="border-t border-slate-100">
              <td className="py-2">{channelLabel(c.channel)}</td>
              {(['urgent_channels', 'routine_channels'] as const).map((list) => (
                <td key={list}>
                  <input type="checkbox" aria-label={list === 'urgent_channels'
                      ? tl(`${channelLabel(c.channel)} for urgent alerts`, `${channelLabel(c.channel)} para alertas urgentes`)
                      : tl(`${channelLabel(c.channel)} for routine alerts`, `${channelLabel(c.channel)} para alertas de rutina`)}
                    checked={state.preferences[list].includes(c.channel)} disabled={busy || !usable(c)}
                    onChange={() => toggle(list, c.channel)} />
                </td>
              ))}
              <td className="text-slate-600">
                {!c.available ? tl('Not switched on', 'No activado') : c.consent ? (
                  <span>
                    {STATUS_LABELS[c.consent.status] ? tl(...STATUS_LABELS[c.consent.status]) : c.consent.status}{c.consent.address ? ` (${c.consent.address})` : ''}
                    {c.consent.status === 'active' && (
                      <button type="button" className="ml-2 text-red-700 underline" disabled={busy} onClick={() => revoke(c.channel)}>{tl('Turn off', 'Apagar')}</button>
                    )}
                  </span>
                ) : c.needs_consent ? tl('Not set up', 'Sin configurar') : tl('Ready', 'Listo')}
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      <div className="flex items-center gap-3">
        <label htmlFor="alert-language" className="text-sm font-medium">{tl('Alert language', 'Idioma de las alertas')}</label>
        <select id="alert-language" value={state.preferences.language} className="border rounded-lg px-2 py-1"
          onChange={(e) => setState({ ...state, preferences: { ...state.preferences, language: e.target.value as 'en' | 'es' } })}>
          <option value="en">English</option>
          <option value="es">Español</option>
        </select>
        <button type="button" onClick={save} disabled={busy} className="rounded-lg bg-blue-600 text-white px-4 py-2 disabled:opacity-50">{tl('Save alert choices', 'Guardar preferencias')}</button>
      </div>

      {phoneAvailable && (
        <div className="space-y-3 border-t border-slate-100 pt-4">
          <h3 className="font-semibold text-slate-800">{tl('Add your phone for text or WhatsApp alerts', 'Agregue su teléfono para recibir alertas por mensaje de texto o WhatsApp')}</h3>
          <select aria-label={tl('Phone channel', 'Canal del teléfono')} value={selectedPhoneChannel} onChange={(e) => setPhoneChannel(e.target.value as 'sms' | 'whatsapp')}
            className="border rounded-lg px-2 py-1">
            {byId.sms?.available && <option value="sms">{tl('Text message (SMS)', 'Mensaje de texto (SMS)')}</option>}
            {byId.whatsapp?.available && <option value="whatsapp">WhatsApp</option>}
          </select>
          <input id="alert-phone" aria-label={tl('Phone number', 'Número de teléfono')} placeholder="+1 305 555 0123" value={phone} maxLength={32}
            onChange={(e) => setPhone(e.target.value)} className="w-full border rounded-lg px-3 py-2" />
          <label className="flex gap-2 text-sm">
            <input id="alert-consent" type="checkbox" checked={agree} onChange={(e) => setAgree(e.target.checked)} />
            {tl('I agree to receive Lion BI work alerts at this number. Message and data rates may apply. Reply STOP at any time to unsubscribe.', 'Acepto recibir alertas de trabajo de Lion BI en este número. Pueden aplicarse cargos por mensajes y datos. Responda STOP en cualquier momento para dejar de recibirlas.')}
          </label>
          <button type="button" onClick={sendCode} disabled={busy || !agree || phone.trim().length < 8}
            className="rounded-lg bg-blue-600 text-white px-4 py-2 disabled:opacity-50">{tl('Send code', 'Enviar código')}</button>
          {codeSent && (
            <div className="flex gap-2">
              <input aria-label={tl('Verification code', 'Código de verificación')} inputMode="numeric" maxLength={6} value={code}
                onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))} className="border rounded-lg px-3 py-2 w-32" />
              <button type="button" onClick={verify} disabled={busy || code.length !== 6}
                className="rounded-lg bg-emerald-600 text-white px-4 py-2 disabled:opacity-50">{tl('Verify', 'Verificar')}</button>
            </div>
          )}
        </div>
      )}

      {byId.telegram?.available && (
        <div className="space-y-2 border-t border-slate-100 pt-4">
          <h3 className="font-semibold text-slate-800">{tl('Connect Telegram', 'Conectar Telegram')}</h3>
          <button type="button" onClick={linkTelegram} disabled={busy} className="rounded-lg border px-4 py-2">{tl('Get Telegram link', 'Obtener enlace de Telegram')}</button>
          {telegramLink && (
            <p className="text-sm">
              1. {tl('Open', 'Abra')} <a className="text-blue-700 underline" href={telegramLink.deep_link} target="_blank" rel="noreferrer">{tl('this Telegram link', 'este enlace de Telegram')}</a>.
              {' '}2. {tl('Press Start. (Or send', 'Presione Iniciar. (O envíe')} <code>/start {telegramLink.code}</code> {tl('to the bot.)', 'al bot.)')}
            </p>
          )}
        </div>
      )}

      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
      {notice && <p role="status" className="text-sm text-emerald-700">{notice}</p>}

      <div className="border-t border-slate-100 pt-4">
        <h3 className="font-semibold text-slate-800">{tl('Recent alert deliveries', 'Alertas enviadas recientemente')}</h3>
        {state.recent_deliveries.length === 0 ? <p className="text-sm text-slate-500">{tl('No alerts sent to you yet.', 'Todavía no se le han enviado alertas.')}</p> : (
          <ul className="text-sm divide-y divide-slate-100">
            {state.recent_deliveries.map((d) => (
              <li key={d.id} className="py-1">{channelLabel(d.channel)} · {d.alert_type} · {d.status}{d.attempts > 1 ? tl(` after ${d.attempts} tries`, ` después de ${d.attempts} intentos`) : ''}</li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}
