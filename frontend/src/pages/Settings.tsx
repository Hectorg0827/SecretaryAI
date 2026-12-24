import React, { useState, useEffect, useCallback, useRef } from 'react';
import clsx from 'clsx';
import {
  Settings as SettingsIcon, Database, ShieldCheck, CreditCard,
  Check, AlertTriangle, Loader2, X, ExternalLink, Copy, Users, Mail, Download, Laptop, Languages, OctagonPause, Bell, Briefcase,
} from 'lucide-react';
import { tl, tr, useT, type TranslationKey } from '../lib/i18n';
import { LanguageSwitcher } from '../components/i18n/LanguageSwitcher';
import { AutomationKillSwitch } from '../components/safety/AutomationKillSwitch';
import { DEFAULT_TIME_ZONE, deviceTimeZone, timeZoneOptions } from '../lib/timeZones';
import { api, IntegrationsResponse } from '../lib/api';
import { safeExternalHref } from '../lib/safeUrl';
import { DEFAULT_DESKTOP_DOWNLOADS, detectUserOS } from '../components/onboarding/OnboardingChecklist';
import { BillingStatus, type BillingReturn } from '../components/BillingStatus';
import { useAuth } from '../hooks/useAuth';
import { TeamSection } from './TeamSection';
import { AlertChannelsSection } from './AlertChannelsSection';
import { IndustryPackageSection } from './IndustryPackageSection';
import { BusinessConnections } from '../components/connections/BusinessConnections';
import { ARPreviewCheck } from '../components/ARPreviewCheck';
import { GoogleSheetsExport } from '../components/connections/GoogleSheetsExport';
import { QuietHoursSettings } from '../components/lola/QuietHoursSettings';
import toast from 'react-hot-toast';

interface Section { id: string; label: string; labelKey: TranslationKey; icon: React.ElementType; }

const SECTIONS: Section[] = [
  { id: 'integrations', label: 'Integrations', labelKey: 'settings.tab.integrations', icon: Database    },
  { id: 'desktop',      label: 'Desktop App',  labelKey: 'settings.tab.desktop',      icon: Laptop      },
  { id: 'briefing',     label: 'Briefing',     labelKey: 'settings.tab.briefing',     icon: Mail        },
  { id: 'automation',   label: 'Stop automation', labelKey: 'settings.tab.automation', icon: OctagonPause },
  { id: 'language',     label: 'Language',     labelKey: 'settings.tab.language',     icon: Languages   },
  { id: 'security',     label: 'Security',     labelKey: 'settings.tab.security',     icon: ShieldCheck },
  { id: 'alerts',       label: 'Alerts',       labelKey: 'settings.tab.alerts',       icon: Bell        },
  { id: 'industry',     label: 'Industry package', labelKey: 'settings.tab.industry', icon: Briefcase   },
  { id: 'team',         label: 'Team',         labelKey: 'settings.tab.team',         icon: Users       },
  { id: 'billing',      label: 'Billing',      labelKey: 'settings.tab.billing',      icon: CreditCard  },
];

export function isValidBriefingEmail(raw: string): boolean {
  const cleaned = raw.trim();
  if (!cleaned) return true;
  return /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(cleaned);
}

/** Browser redirects must be to the exact consent hosts frozen by the OAuth backend. */
export function isTrustedConsentUrl(rawUrl: string, expectedHost: string): boolean {
  try {
    const parsed = new URL(rawUrl);
    return parsed.protocol === 'https:' && parsed.hostname === expectedHost
      && !parsed.username && !parsed.password;
  } catch {
    return false;
  }
}

// ─── Two-Factor Authentication section ────────────────────────────────────────

export function TwoFASection() {
  type Step = 'idle' | 'setup' | 'verify' | 'enabled';

  const [step,     setStep]     = useState<Step>('idle');
  const [secret,   setSecret]   = useState('');
  const [code,     setCode]     = useState('');
  const [loading,  setLoading]  = useState(false);
  const [enabled,  setEnabled]  = useState(false);
  const [disCode,  setDisCode]  = useState('');
  const [disOpen,  setDisOpen]  = useState(false);
  const [statusLoading, setStatusLoading] = useState(true);
  const [statusError, setStatusError] = useState(false);

  const refreshEnrollment = useCallback(async () => {
    setStatusLoading(true);
    try {
      const result = await api.get<{ totp_enabled: boolean }>('/auth/me');
      if (typeof result.totp_enabled !== 'boolean') throw new Error('Missing enrollment state');
      setEnabled(result.totp_enabled);
      setStatusError(false);
      setStep(result.totp_enabled ? 'enabled' : 'idle');
    } catch {
      setStatusError(true);
    } finally {
      setStatusLoading(false);
    }
  }, []);

  useEffect(() => { refreshEnrollment(); }, [refreshEnrollment]);

  // Start 2FA setup — request a new TOTP secret from the backend
  const startSetup = async () => {
    if (statusLoading || statusError || enabled) return;
    setLoading(true);
    try {
      const res = await api.post<{ secret: string; otpauth_url: string }>('/auth/2fa/setup', {});
      setSecret(res.secret);
      setStep('setup');
    } catch {
      toast.error(tl('Could not start 2FA setup. Please try again.', 'No se pudo iniciar la verificación en dos pasos. Inténtelo de nuevo.'));
    } finally {
      setLoading(false);
    }
  };

  // Verify the TOTP code and activate 2FA
  const verifyCode = async () => {
    if (code.length !== 6) return;
    setLoading(true);
    try {
      await api.post('/auth/2fa/verify', { code });
      setEnabled(true);
      setStatusError(false);
      setStep('enabled');
      setSecret('');
      setCode('');
      toast.success(tl('Two-factor authentication enabled.', 'Verificación en dos pasos activada.'));
    } catch {
      toast.error(tl('Invalid code. Try again.', 'Código incorrecto. Inténtelo de nuevo.'));
    } finally {
      setLoading(false);
    }
  };

  // Disable 2FA after verifying identity
  const disable2FA = async () => {
    if (disCode.length !== 6) return;
    setLoading(true);
    try {
      await api.deleteWithBody('/auth/2fa/disable', { code: disCode });
      setEnabled(false);
      setStatusError(false);
      setStep('idle');
      setDisCode('');
      setDisOpen(false);
      toast.success(tl('Two-factor authentication disabled.', 'Verificación en dos pasos desactivada.'));
    } catch {
      toast.error(tl('Invalid code. Could not disable 2FA.', 'Código incorrecto. No se pudo desactivar.'));
    } finally {
      setLoading(false);
    }
  };

  const copySecret = () => {
    navigator.clipboard.writeText(secret);
    toast.success(tl('Secret copied to clipboard', 'Clave copiada'));
  };

  return (
    <div className="space-y-0">
      <SettingRow label={tl('Two-Factor Authentication', 'Verificación en dos pasos')} description={tl('Require a time-based one-time code in addition to your password.', 'Pide un código temporal además de su contraseña.')}>
        {statusLoading ? (
          <span role="status" className="text-xs text-slate-500">{tl('Checking MFA status…', 'Revisando el estado…')}</span>
        ) : statusError ? (
          <button onClick={refreshEnrollment} type="button" className="text-xs text-amber-700 underline">
            {tl('MFA status unavailable — retry', 'Estado no disponible — reintentar')}
          </button>
        ) : step === 'idle' && !enabled && (
          <button
            onClick={startSetup}
            disabled={loading}
            className="px-3 py-1.5 text-xs font-medium text-white bg-blue-600 hover:bg-blue-700 rounded-lg transition-colors disabled:opacity-50 flex items-center gap-1.5"
          >
            {loading && <Loader2 size={11} className="animate-spin" />}
            {tl('Enable', 'Activar')}
          </button>
        )}
        {!statusLoading && !statusError && enabled && (
          <div className="flex items-center gap-2">
            <span className="flex items-center gap-1 text-xs text-emerald-600 font-medium">
              <Check size={12} /> {tl('Active', 'Activa')}
            </span>
            <button
              onClick={() => setDisOpen(true)}
              className="px-3 py-1.5 text-xs font-medium text-slate-600 border border-slate-200 hover:bg-slate-50 rounded-lg transition-colors"
            >
              {tl('Disable', 'Desactivar')}
            </button>
          </div>
        )}
      </SettingRow>

      {/* Step: show QR + secret */}
      {step === 'setup' && (
        <div className="py-5 space-y-4 border-b border-slate-100">
          <p className="text-sm text-slate-600">
            {tl('Add the setup key below to your authenticator app manually, then enter its 6-digit code to confirm.', 'Agregue la clave de abajo en su aplicación de autenticación y luego escriba el código de 6 dígitos para confirmar.')}
          </p>

          {/* Do not send a TOTP enrollment URI or secret to an external QR service. */}
          <div className="flex items-center gap-4">
            <p className="text-xs text-slate-600 max-w-40">{tl('For your security, enter the setup key manually in your authenticator app. Lion BI never sends it to a QR-image provider.', 'Por su seguridad, escriba la clave a mano en su aplicación de autenticación. Lion BI nunca la envía a un proveedor de códigos QR.')}</p>
            <div className="min-w-0">
              <p className="text-xs text-slate-500 mb-1">{tl('Authenticator setup key:', 'Clave de configuración:')}</p>
              <div className="flex items-center gap-2 bg-slate-50 border border-slate-200 rounded-lg px-3 py-2">
                <code className="text-xs font-mono text-slate-700 break-all">{secret}</code>
                <button onClick={copySecret} className="flex-shrink-0 text-slate-400 hover:text-slate-600">
                  <Copy size={13} />
                </button>
              </div>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <input
              type="text"
              inputMode="numeric"
              maxLength={6}
              value={code}
              onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))}
              placeholder="000000"
              className="w-32 px-3 py-2 text-sm border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-400 font-mono text-center tracking-widest"
            />
            <button
              onClick={verifyCode}
              disabled={loading || code.length !== 6}
              className="px-4 py-2 text-sm font-medium text-white bg-blue-600 hover:bg-blue-700 rounded-lg disabled:opacity-50 transition-colors flex items-center gap-1.5"
            >
              {loading && <Loader2 size={13} className="animate-spin" />}
              {tl('Verify & activate', 'Verificar y activar')}
            </button>
            <button onClick={() => { setStep('idle'); setSecret(''); }} className="text-xs text-slate-400 hover:text-slate-600 px-2">
              {tl('Cancel', 'Cancelar')}
            </button>
          </div>
        </div>
      )}

      {/* Disable confirmation */}
      {disOpen && (
        <div className="py-5 border-b border-slate-100 space-y-3">
          <p className="text-sm text-slate-600">{tl('Enter the 6-digit code from your authenticator app to confirm.', 'Escriba el código de 6 dígitos de su aplicación de autenticación para confirmar.')}</p>
          <div className="flex items-center gap-2">
            <input
              type="text"
              inputMode="numeric"
              maxLength={6}
              value={disCode}
              onChange={(e) => setDisCode(e.target.value.replace(/\D/g, ''))}
              placeholder="000000"
              className="w-32 px-3 py-2 text-sm border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-red-400 font-mono text-center tracking-widest"
              autoFocus
            />
            <button
              onClick={disable2FA}
              disabled={loading || disCode.length !== 6}
              className="px-4 py-2 text-sm font-medium text-white bg-red-600 hover:bg-red-700 rounded-lg disabled:opacity-50 transition-colors flex items-center gap-1.5"
            >
              {loading && <Loader2 size={13} className="animate-spin" />}
              {tl('Disable 2FA', 'Desactivar verificación')}
            </button>
            <button onClick={() => { setDisOpen(false); setDisCode(''); }} className="text-xs text-slate-400 hover:text-slate-600 px-2">
              {tl('Cancel', 'Cancelar')}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

// ─── Sub-components ───────────────────────────────────────────────────────────

function SettingRow({ label, description, children }: { label: string; description?: string; children: React.ReactNode }) {
  return (
    <div className="flex items-center gap-4 py-4 border-b border-slate-100 last:border-0">
      <div className="flex-1">
        <div className="text-sm font-medium text-slate-800">{label}</div>
        {description && <div className="text-xs text-slate-400 mt-0.5">{description}</div>}
      </div>
      {children}
    </div>
  );
}

// ─── QB Desktop setup modal (agentic) ─────────────────────────────────────────

type QBDStep = 'start' | 'waiting' | 'done' | 'error';

function QBDSetupModal({ onClose, onConnected }: { onClose: () => void; onConnected: () => void }) {
  const [step, setStep]           = useState<QBDStep>('start');
  const [starting, setStarting]   = useState(false);
  const [statusMsg, setStatusMsg] = useState('');
  const [errorMsg, setErrorMsg]   = useState('');
  const [authorizationUrl, setAuthorizationUrl] = useState<string | null>(null);
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const failuresRef = useRef(0);

  // Clean up polling when modal unmounts
  useEffect(() => () => { if (pollRef.current) clearInterval(pollRef.current); }, []);

  const startSetup = async () => {
    setStarting(true);
    try {
      const data = await api.setup.qbdStart();
      const url = new URL(data.auth_flow_url);
      if (url.protocol !== 'https:' || url.username || url.password) {
        throw new Error('Untrusted QuickBooks authorization URL');
      }
      setAuthorizationUrl(url.toString());
      setStep('waiting');
      setStatusMsg(tl('Open the authorization link below, then follow the QuickBooks prompts.', 'Abra el enlace de autorización de abajo y siga las indicaciones de QuickBooks.'));
      beginPolling();
    } catch (e: any) {
      setErrorMsg(e.message ?? tl('Could not start setup. Check that Conductor is configured.', 'No se pudo iniciar la configuración. Inténtelo de nuevo o avise a soporte.'));
      setStep('error');
    } finally {
      setStarting(false);
    }
  };

  const beginPolling = () => {
    if (pollRef.current) clearInterval(pollRef.current);
    failuresRef.current = 0;
    pollRef.current = setInterval(async () => {
      try {
        const status = await api.setup.qbdStatus();
        failuresRef.current = 0;
        setStatusMsg(status.message);
        if (status.status === 'error') {
          if (pollRef.current) clearInterval(pollRef.current);
          setErrorMsg(status.message);
          setStep('error');
          return;
        }
        if (status.connected) {
          if (pollRef.current) clearInterval(pollRef.current);
          setStep('done');
          onConnected();
        }
      } catch {
        failuresRef.current += 1;
        if (failuresRef.current >= 3) {
          if (pollRef.current) clearInterval(pollRef.current);
          setErrorMsg(tl('QuickBooks connection status could not be verified after repeated attempts.', 'No se pudo verificar la conexión con QuickBooks después de varios intentos.'));
          setStep('error');
        }
      }
    }, 5000);
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/30">
      <div className="bg-white rounded-xl shadow-xl border border-slate-100 w-full max-w-md p-6">
        {/* Header */}
        <div className="flex items-center justify-between mb-5">
          <h2 className="text-base font-bold text-slate-900">{tl('Connect QuickBooks Desktop', 'Conectar QuickBooks Desktop')}</h2>
          <button onClick={onClose} className="text-slate-400 hover:text-slate-600"><X size={16} /></button>
        </div>

        {step === 'start' && (
          <>
            <p className="text-sm text-slate-600 mb-4 leading-relaxed">
              {tl('Click “Open Setup” — a browser window will guide you through downloading a small file and authorizing access in QuickBooks. No technical knowledge needed.',
                'Haga clic en “Abrir configuración”: una ventana del navegador le guiará para descargar un archivo pequeño y autorizar el acceso en QuickBooks. No necesita conocimientos técnicos.')}
            </p>
            <div className="bg-slate-50 rounded-lg p-3 mb-5 space-y-2">
              {[
                tl('A setup page opens in your browser', 'Se abre una página de configuración en su navegador'),
                tl('Download the .QWC file when prompted', 'Descargue el archivo .QWC cuando se lo pida'),
                tl('Open it — QuickBooks will ask for permission', 'Ábralo: QuickBooks le pedirá permiso'),
                tl('Click "Yes, always allow access"', 'Haga clic en "Yes, always allow access" (Sí, permitir siempre)'),
              ].map((txt, i) => (
                <div key={i} className="flex items-start gap-2.5">
                  <span className="flex-shrink-0 w-5 h-5 rounded-full bg-blue-600 text-white text-xs font-bold flex items-center justify-center mt-0.5">{i + 1}</span>
                  <span className="text-xs text-slate-600">{txt}</span>
                </div>
              ))}
            </div>
            <div className="flex gap-3">
              <button onClick={onClose} className="flex-1 px-4 py-2 text-sm font-medium text-slate-600 border border-slate-200 rounded-lg hover:bg-slate-50 transition-colors">
                {tl('Cancel', 'Cancelar')}
              </button>
              <button
                onClick={startSetup}
                disabled={starting}
                className="flex-1 px-4 py-2 text-sm font-medium text-white bg-blue-600 hover:bg-blue-700 disabled:opacity-60 rounded-lg transition-colors flex items-center justify-center gap-2"
              >
                {starting ? <Loader2 size={14} className="animate-spin" /> : <ExternalLink size={14} />}
                {starting ? tl('Opening…', 'Abriendo…') : tl('Open Setup', 'Abrir configuración')}
              </button>
            </div>
          </>
        )}

        {step === 'waiting' && (
          <>
            <div className="flex flex-col items-center py-4 gap-3">
              <Loader2 size={32} className="animate-spin text-blue-600" />
              <p className="text-sm font-medium text-slate-700">{tl('Waiting for QuickBooks…', 'Esperando a QuickBooks…')}</p>
              <p className="text-xs text-slate-400 text-center leading-relaxed">{statusMsg}</p>
            </div>
            <p className="text-xs text-slate-400 text-center mb-4">
              {tl('Complete the steps in the browser window, then authorize in QuickBooks when prompted.', 'Complete los pasos en la ventana del navegador y autorice en QuickBooks cuando se lo pida.')}
            </p>
            {safeExternalHref(authorizationUrl) && (
              <a href={safeExternalHref(authorizationUrl)!} target="_blank" rel="noopener noreferrer"
                className="w-full px-4 py-2 text-sm font-medium text-blue-600 border border-blue-200 rounded-lg hover:bg-blue-50 transition-colors flex items-center justify-center gap-1.5">
                <ExternalLink size={13} /> {tl('Open QuickBooks authorization', 'Abrir autorización de QuickBooks')}
              </a>
            )}
          </>
        )}

        {step === 'done' && (
          <div className="flex flex-col items-center py-4 gap-3 text-center">
            <div className="w-12 h-12 rounded-full bg-emerald-100 flex items-center justify-center">
              <Check size={24} className="text-emerald-600" />
            </div>
            <p className="text-sm font-bold text-slate-800">{tl('QuickBooks authorization is active', 'La autorización de QuickBooks está activa')}</p>
            <p className="text-xs text-slate-500">{tl('The provider reports an active connection. First successful data sync and freshness still require verification.', 'La conexión está activa. Todavía falta confirmar la primera lectura de datos.')}</p>
            <button onClick={onClose} className="mt-2 px-6 py-2 text-sm font-medium text-white bg-blue-600 hover:bg-blue-700 rounded-lg transition-colors">
              {tl('Done', 'Listo')}
            </button>
          </div>
        )}

        {step === 'error' && (
          <div className="flex flex-col items-center py-4 gap-3 text-center">
            <div className="w-12 h-12 rounded-full bg-red-50 flex items-center justify-center">
              <AlertTriangle size={24} className="text-red-500" />
            </div>
            <p className="text-sm font-bold text-slate-800">{tl('Setup failed', 'La configuración falló')}</p>
            <p className="text-xs text-slate-400">{errorMsg}</p>
            <div className="flex gap-3 mt-2 w-full">
              <button onClick={onClose} className="flex-1 px-4 py-2 text-sm font-medium text-slate-600 border border-slate-200 rounded-lg hover:bg-slate-50 transition-colors">{tl('Cancel', 'Cancelar')}</button>
              <button onClick={() => { setStep('start'); setErrorMsg(''); }} className="flex-1 px-4 py-2 text-sm font-medium text-white bg-blue-600 hover:bg-blue-700 rounded-lg transition-colors">{tl('Try Again', 'Intentar de nuevo')}</button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

// ─── Integration row ──────────────────────────────────────────────────────────

interface IntegrationRowProps {
  label: string;
  description: string;
  connected: boolean;
  needsReconnect?: boolean;
  loading: boolean;
  onConnect: () => void;
  onDisconnect: () => void;
  connectLabel?: string;
  reconnectLabel?: string;
  canManage: boolean;
}

export function IntegrationRow({
  label, description, connected, needsReconnect = false, loading, onConnect, onDisconnect,
  connectLabel = tl('Connect', 'Conectar'), reconnectLabel, canManage,
}: IntegrationRowProps) {
  return (
    <div className="flex flex-wrap items-center gap-4 py-4 border-b border-slate-100 last:border-0">
      <div className="flex-1">
        <div className="text-sm font-medium text-slate-800">{label}</div>
        <div className="text-xs text-slate-400 mt-0.5">{description}</div>
      </div>

      <div className={clsx(
        'flex items-center gap-1.5 text-xs font-medium px-2.5 py-1 rounded-lg flex-shrink-0',
        connected ? 'bg-emerald-50 text-emerald-700' : needsReconnect ? 'bg-amber-50 text-amber-700' : 'bg-slate-100 text-slate-500',
      )}>
        {loading
          ? <Loader2 size={11} className="animate-spin" />
          : connected ? <Check size={11} /> : <AlertTriangle size={11} />}
        {loading ? tl('Checking…', 'Revisando…') : connected ? tl('Connected', 'Conectado') : needsReconnect ? tl('Reconnect required', 'Hay que reconectar') : tl('Not connected', 'Sin conectar')}
      </div>

      {loading ? null : !canManage ? (
        <span className="text-xs text-slate-500">{tl('Owner permission required', 'Se necesita permiso del dueño')}</span>
      ) : connected ? (
        <div className="flex flex-wrap items-center gap-2">
          {reconnectLabel && (
            <button
              onClick={onConnect}
              className="flex items-center gap-1 text-xs text-blue-600 hover:text-blue-700 font-medium border border-blue-200 rounded-lg px-2.5 py-1.5 bg-blue-50 hover:bg-blue-100 transition-colors"
            >
              {reconnectLabel} <ExternalLink size={11} />
            </button>
          )}
          <button
            onClick={onDisconnect}
            className="text-xs text-red-500 hover:text-red-600 font-medium border border-red-100 rounded-lg px-2.5 py-1.5 bg-red-50 hover:bg-red-100 transition-colors flex-shrink-0"
          >
            {tl('Disconnect', 'Desconectar')}
          </button>
        </div>
      ) : (
        <button
          onClick={onConnect}
          className="flex items-center gap-1 text-xs text-blue-600 hover:text-blue-700 font-medium border border-blue-200 rounded-lg px-2.5 py-1.5 bg-blue-50 hover:bg-blue-100 transition-colors flex-shrink-0"
        >
          {needsReconnect ? tl('Reconnect with Intuit', 'Reconectar con Intuit') : connectLabel} <ExternalLink size={11} />
        </button>
      )}
    </div>
  );
}

/** Where Stripe sent the owner back from (?billing=success|cancelled|portal). */
function readBillingReturn(): BillingReturn | null {
  const value = new URLSearchParams(window.location.search).get('billing');
  return value === 'success' || value === 'cancelled' || value === 'portal' ? value : null;
}

export function BriefingSection() {
  const { t } = useT();
  const deviceZone = deviceTimeZone();
  const [enabled, setEnabled] = useState(true);
  const [alertEmail, setAlertEmail] = useState('');
  const [language, setLanguage] = useState('English');
  const [timezone, setTimezone] = useState(DEFAULT_TIME_ZONE);
  const [ownerEmail, setOwnerEmail] = useState('');
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [loadError, setLoadError] = useState(false);

  const loadSettings = useCallback(async () => {
    setLoading(true);
    try {
      const [res, me] = await Promise.all([
        api.settings.getCompany(),
        api.get<{ email?: string }>('/auth/me').catch(() => ({ email: '' })),
      ]);
      const s = res.settings ?? {};
      setEnabled(s.morning_briefing_enabled ?? true);
      setAlertEmail(s.alert_email ?? '');
      setLanguage(s.preferred_language || 'English');
      setTimezone(s.timezone || DEFAULT_TIME_ZONE);
      setOwnerEmail(typeof me.email === 'string' ? me.email : '');
      setLoadError(false);
    } catch {
      setLoadError(true);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { loadSettings(); }, [loadSettings]);

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = alertEmail.trim();
    if (!isValidBriefingEmail(cleaned)) {
      toast.error(tr('briefing.invalidEmail'));
      return;
    }
    setSaving(true);
    try {
      await api.settings.updateCompany({
        morning_briefing_enabled: enabled,
        alert_email: cleaned,
        preferred_language: language,
        timezone,
      });
      setAlertEmail(cleaned);
      toast.success(tr('briefing.saved'));
    } catch {
      toast.error(tr('briefing.saveFailed'));
    } finally {
      setSaving(false);
    }
  };

  if (loading) {
    return (
      <div className="rounded-xl border border-slate-100 bg-white p-5 text-xs text-slate-500 flex items-center gap-2">
        <Loader2 size={14} className="animate-spin" /> {t('briefing.loading')}
      </div>
    );
  }

  if (loadError) {
    return (
      <div role="alert" className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">
        {t('briefing.unavailable')}{' '}
        <button type="button" onClick={loadSettings} className="underline font-medium">{t('common.retry')}</button>
      </div>
    );
  }

  return (
    <form onSubmit={handleSave} aria-label={t('briefing.formLabel')} className="rounded-xl border border-slate-100 bg-white shadow-sm p-5 space-y-5">
      <div className="flex items-start justify-between gap-4 border-b border-slate-100 pb-4">
        <div>
          <label htmlFor="morning-briefing-enabled" className="text-sm font-medium text-slate-800">
            {t('briefing.enabledLabel')}
          </label>
          <p className="text-xs text-slate-400 mt-0.5">
            {t('briefing.enabledHelp')}
          </p>
        </div>
        <input
          id="morning-briefing-enabled"
          type="checkbox"
          checked={enabled}
          onChange={(e: React.ChangeEvent<HTMLInputElement>) => setEnabled(e.target.checked)}
          className="mt-1 h-4 w-4 rounded border-slate-300 text-blue-600 focus:ring-blue-500"
        />
      </div>

      <div className="space-y-1.5 border-b border-slate-100 pb-4">
        <div className="flex items-center justify-between gap-2">
          <label htmlFor="briefing-alert-email" className="text-sm font-medium text-slate-800">
            {t('briefing.recipient')}
          </label>
          {ownerEmail && alertEmail.trim() !== ownerEmail && (
            <button
              type="button"
              onClick={() => setAlertEmail(ownerEmail)}
              className="text-xs text-blue-600 hover:text-blue-700 font-medium"
            >
              {t('briefing.useMyEmail', { email: ownerEmail })}
            </button>
          )}
        </div>
        <input
          id="briefing-alert-email"
          type="email"
          value={alertEmail}
          onChange={(e: React.ChangeEvent<HTMLInputElement>) => setAlertEmail(e.target.value)}
          placeholder={t('briefing.recipientPlaceholder')}
          className="w-full rounded-lg border border-slate-200 px-3 py-2 text-sm text-slate-800 focus:border-blue-500 focus:outline-none"
        />
        <p className="text-xs text-slate-400">
          {t('briefing.recipientHelp')}
        </p>
      </div>

      <div className="space-y-1.5 border-b border-slate-100 pb-4">
        <div className="flex items-center justify-between gap-2">
          <label htmlFor="briefing-timezone" className="text-sm font-medium text-slate-800">
            {t('briefing.timezone')}
          </label>
          {deviceZone && deviceZone !== timezone && (
            <button
              type="button"
              onClick={() => setTimezone(deviceZone)}
              className="text-xs text-blue-600 hover:text-blue-700 font-medium"
            >
              {t('briefing.useMyTimezone', { zone: deviceZone.replace(/_/g, ' ') })}
            </button>
          )}
        </div>
        <select
          id="briefing-timezone"
          value={timezone}
          onChange={(e: React.ChangeEvent<HTMLSelectElement>) => setTimezone(e.target.value)}
          className="w-full rounded-lg border border-slate-200 px-3 py-2 text-sm text-slate-800 bg-white focus:border-blue-500 focus:outline-none"
        >
          {timeZoneOptions(timezone).map((zone) => (
            <option key={zone} value={zone}>{zone.replace(/_/g, ' ')}</option>
          ))}
        </select>
        <p className="text-xs text-slate-400">{t('briefing.timezoneHelp')}</p>
      </div>

      <div className="space-y-1.5 pb-1">
        <label htmlFor="briefing-language" className="text-sm font-medium text-slate-800">
          {t('briefing.language')}
        </label>
        <select
          id="briefing-language"
          value={language}
          onChange={(e: React.ChangeEvent<HTMLSelectElement>) => setLanguage(e.target.value)}
          className="w-full rounded-lg border border-slate-200 px-3 py-2 text-sm text-slate-800 bg-white focus:border-blue-500 focus:outline-none"
        >
          <option value="English">English</option>
          <option value="Spanish">Español</option>
        </select>
      </div>

      <div className="flex justify-end pt-2">
        <button
          type="submit"
          disabled={saving}
          className="px-4 py-2 text-xs font-medium text-white bg-blue-600 hover:bg-blue-700 rounded-lg transition-colors disabled:opacity-50 flex items-center gap-1.5"
        >
          {saving && <Loader2 size={12} className="animate-spin" />}
          {t('briefing.save')}
        </button>
      </div>
    </form>
  );
}

function LanguageSection() {
  const { t } = useT();
  return (
    <section aria-label={t('settings.tab.language')} className="rounded-xl border border-slate-100 bg-white shadow-sm p-5 space-y-3">
      <h2 className="text-sm font-semibold text-slate-800">{t('settings.language.title')}</h2>
      <p className="text-xs text-slate-500">{t('language.hint')}</p>
      <LanguageSwitcher tone="light" />
      <p className="text-xs text-slate-400">{t('settings.language.companyNote')}</p>
    </section>
  );
}

function DesktopAppSection({ onOpenQBDSetup, canManageQBD }: { onOpenQBDSetup: () => void; canManageQBD: boolean }) {
  const userOS = detectUserOS();
  const downloads = DEFAULT_DESKTOP_DOWNLOADS;
  const winExe = safeExternalHref(downloads.windows_exe);
  const winMsi = safeExternalHref(downloads.windows_msi);
  const macArm = safeExternalHref(downloads.mac_apple_silicon_dmg);
  const macIntel = safeExternalHref(downloads.mac_intel_dmg);

  return (
    <div aria-label={tl('Desktop Companion downloads', 'Descargas de la aplicación de escritorio')} className="rounded-xl border border-slate-100 bg-white shadow-sm p-5 space-y-5">
      <div>
        <h2 className="text-sm font-bold text-slate-900">
          {tl('Lion BI Desktop Companion', 'Aplicación de escritorio Lion BI')} (v{downloads.version})
        </h2>
        <p className="text-xs text-slate-500 mt-1 leading-relaxed">
          {tl('Install the Desktop Companion on the Windows computer that runs QuickBooks Desktop, or on your Mac for instant desktop access. No technical configuration required.', 'Instale la aplicación en la computadora con Windows donde usa QuickBooks Desktop, o en su Mac para tener acceso desde el escritorio. No requiere configuración técnica.')}
        </p>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
        <div className={clsx(
          'rounded-xl border p-4 space-y-3',
          userOS === 'windows' ? 'border-blue-300 bg-blue-50/50' : 'border-slate-200 bg-slate-50/40',
        )}>
          <div className="flex items-center justify-between">
            <span className="text-sm font-semibold text-slate-800">{tl('Windows PC', 'PC con Windows')}</span>
            {userOS === 'windows' && (
              <span className="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-blue-100 text-blue-700">
                {tl('Detected for your computer', 'Detectado para su computadora')}
              </span>
            )}
          </div>
          <p className="text-xs text-slate-500">
            {tl('Recommended for Windows 10 & 11 (especially machines running QuickBooks Desktop).', 'Recomendado para Windows 10 y 11 (sobre todo si usa QuickBooks Desktop).')}
          </p>
          <div className="flex flex-wrap gap-2">
            {winExe && (
              <a
                href={winExe}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-semibold bg-blue-600 text-white hover:bg-blue-700 transition-colors"
              >
                <Download size={13} /> {tl('Download Windows Installer (.exe)', 'Descargar instalador para Windows (.exe)')}
              </a>
            )}
            {winMsi && (
              <a
                href={winMsi}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs font-medium border border-slate-200 bg-white text-slate-700 hover:bg-slate-50 transition-colors"
              >
                Windows MSI
              </a>
            )}
          </div>
        </div>

        <div className={clsx(
          'rounded-xl border p-4 space-y-3',
          userOS === 'mac' ? 'border-blue-300 bg-blue-50/50' : 'border-slate-200 bg-slate-50/40',
        )}>
          <div className="flex items-center justify-between">
            <span className="text-sm font-semibold text-slate-800">Mac (macOS)</span>
            {userOS === 'mac' && (
              <span className="text-[11px] font-semibold px-2 py-0.5 rounded-full bg-blue-100 text-blue-700">
                {tl('Detected for your computer', 'Detectado para su computadora')}
              </span>
            )}
          </div>
          <p className="text-xs text-slate-500">
            {tl('For Apple Silicon Macs (M1, M2, M3, M4 — 2020 and newer) or older Intel Macs.', 'Para Mac con Apple Silicon (M1, M2, M3, M4; 2020 en adelante) o Mac Intel más antiguas.')}
          </p>
          <div className="flex flex-wrap gap-2">
            {macArm && (
              <a
                href={macArm}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-xs font-semibold bg-blue-600 text-white hover:bg-blue-700 transition-colors"
              >
                <Download size={13} /> {tl('Download for Mac (Apple Silicon)', 'Descargar para Mac (Apple Silicon)')}
              </a>
            )}
            {macIntel && (
              <a
                href={macIntel}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg text-xs font-medium border border-slate-200 bg-white text-slate-700 hover:bg-slate-50 transition-colors"
              >
                Mac (Intel)
              </a>
            )}
          </div>
        </div>
      </div>

      <div className="rounded-lg bg-slate-50 border border-slate-200 p-4 space-y-2">
        <div className="text-xs font-semibold text-slate-800">{tl('3 Simple Steps After Downloading:', '3 pasos sencillos después de descargar:')}</div>
        <ol className="list-decimal list-inside text-xs text-slate-600 space-y-1.5 leading-relaxed">
          <li>
            <strong>{tl('Open the downloaded installer', 'Abra el instalador descargado')}</strong>{' '}
            {tl('(on Windows, if a blue SmartScreen prompt appears, click More info → Run anyway; on Mac, drag it to Applications, then right-click and choose Open).',
              '(en Windows, si aparece un aviso azul de SmartScreen, haga clic en Más información → Ejecutar de todas formas; en Mac, arrástrelo a Aplicaciones, haga clic derecho y elija Abrir).')}
          </li>
          <li>
            <strong>{tl('Sign in with your Lion BI email and password', 'Inicie sesión con su correo y contraseña de Lion BI')}</strong>{' '}
            {tl('— the same login you use here.', '— los mismos que usa aquí.')}
          </li>
          <li>
            <strong>{tl('Using QuickBooks Desktop?', '¿Usa QuickBooks Desktop?')}</strong>{' '}
            {tl('Keep QuickBooks open and follow the guided prompt (click “Yes, always allow access” when QuickBooks asks).',
              'Mantenga QuickBooks abierto y siga las indicaciones (haga clic en “Yes, always allow access” cuando QuickBooks lo pida).')}
          </li>
        </ol>
        {canManageQBD && (
          <div className="pt-2">
            <button
              type="button"
              onClick={onOpenQBDSetup}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-blue-700 bg-blue-50 border border-blue-200 rounded-lg hover:bg-blue-100 transition-colors"
            >
              {tl('Launch Guided QuickBooks Desktop Setup', 'Abrir la configuración guiada de QuickBooks Desktop')} <ExternalLink size={12} />
            </button>
          </div>
        )}
      </div>
    </div>
  );
}

// ─── Main component ───────────────────────────────────────────────────────────

function readInitialTab(role: string, billingReturn: BillingReturn | null): string {
  if (billingReturn && role === 'owner') return 'billing';
  const requested = new URLSearchParams(window.location.search).get('tab');
  const validForOwner = new Set(['integrations', 'desktop', 'briefing', 'automation', 'language', 'security', 'alerts', 'industry', 'team', 'billing']);
  const validForManager = new Set(['integrations', 'desktop', 'automation', 'language', 'security', 'alerts']);
  const allowed = role === 'owner' ? validForOwner : validForManager;
  return requested && allowed.has(requested) ? requested : 'integrations';
}

export function Settings() {
  const { role } = useAuth();
  const { t } = useT();
  const sections = role === 'owner'
    ? SECTIONS
    : SECTIONS.filter((section) => section.id !== 'billing' && section.id !== 'team' && section.id !== 'briefing' && section.id !== 'industry');
  const [billingReturn] = useState(readBillingReturn);
  const [active, setActive] = useState(() => readInitialTab(role, billingReturn));

  // Drop the Stripe or onboarding deep-link markers so a reload stays clean.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get('setup') === 'qbd' && role === 'owner') {
      setShowQBDModal(true);
    }
    if (!params.has('billing') && !params.has('tab') && !params.has('setup')) return;
    const clean = new URL(window.location.href);
    clean.searchParams.delete('billing');
    clean.searchParams.delete('tab');
    clean.searchParams.delete('setup');
    window.history.replaceState({}, '', clean.toString());
  }, [role]);

  // Integration state
  const [integrations, setIntegrations] = useState<IntegrationsResponse | null>(null);
  const [integLoading, setIntegLoading]   = useState(true);
  const [integError, setIntegError] = useState(false);
  const [actionLoading, setActionLoading] = useState<Record<string, boolean>>({});
  const [showQBDModal, setShowQBDModal] = useState(false);

  // ── Load integration statuses on mount ────────────────────────────────────
  const loadIntegrations = useCallback(async () => {
    setIntegLoading(true);
    try {
      const data = await api.settings.integrations();
      setIntegrations(data);
      setIntegError(false);
    } catch {
      setIntegrations(null);
      setIntegError(true);
    } finally {
      setIntegLoading(false);
    }
  }, []);

  useEffect(() => { loadIntegrations(); }, [loadIntegrations]);

  // ── Handle OAuth return params (?qbo=connected, ?gmail=connected, etc.) ──
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const qbo   = params.get('qbo');
    const gmail = params.get('gmail');
    const outlook = params.get('outlook');
    if (qbo === 'connected') {
      toast(tl('Returned from QuickBooks authorization. Verify the status below.', 'Regresó de la autorización de QuickBooks. Revise el estado abajo.'));
      loadIntegrations();
    } else if (qbo === 'error') {
      toast.error(tl('QuickBooks authorization was not completed.', 'La autorización de QuickBooks no se completó.'));
    }

    if (gmail === 'connected') {
      toast(tl('Returned from Google authorization. Verify the status below.', 'Regresó de la autorización de Google. Revise el estado abajo.'));
      loadIntegrations();
    } else if (gmail === 'error') {
      toast.error(tl('Google authorization was not completed.', 'La autorización de Google no se completó.'));
    }

    if (outlook === 'connected') {
      toast(tl('Returned from Microsoft authorization. Verify the Outlook status below.', 'Regresó de la autorización de Microsoft. Revise el estado de Outlook abajo.'));
      loadIntegrations();
    } else if (outlook === 'error') {
      toast.error(tl('Microsoft authorization was not completed.', 'La autorización de Microsoft no se completó.'));
    }

    // Clean up URL params without triggering a reload
    if (qbo || gmail || outlook) {
      const clean = new URL(window.location.href);
      clean.searchParams.delete('qbo');
      clean.searchParams.delete('gmail');
      clean.searchParams.delete('outlook');
      clean.searchParams.delete('reason');
      window.history.replaceState({}, '', clean.toString());
    }
  }, [loadIntegrations]);

  // ── Helpers ───────────────────────────────────────────────────────────────
  const setLoading = (key: string, val: boolean) =>
    setActionLoading((prev) => ({ ...prev, [key]: val }));

  const connectQBO = async () => {
    setLoading('qbo', true);
    try {
      const { url } = await api.settings.qboConnectUrl();
      if (!isTrustedConsentUrl(url, 'appcenter.intuit.com')) throw new Error('Untrusted consent URL');
      window.location.href = url;
    } catch {
      toast.error(tl('Could not start QuickBooks connection', 'No se pudo iniciar la conexión con QuickBooks'));
      setLoading('qbo', false);
    }
  };

  const disconnectQBO = async () => {
    setLoading('qbo', true);
    try {
      await api.settings.qboDisconnect();
      toast.success(tl('QuickBooks Online disconnected', 'QuickBooks Online desconectado'));
      await loadIntegrations();
    } catch {
      toast.error(tl('Failed to disconnect QuickBooks', 'No se pudo desconectar QuickBooks'));
    } finally {
      setLoading('qbo', false);
    }
  };

  const onQBDConnected = async () => {
    toast(tl('QuickBooks Desktop authorization active. First sync and data freshness still need verification.', 'Autorización de QuickBooks Desktop activa. Falta confirmar la primera lectura de datos.'));
    await loadIntegrations();
  };

  const disconnectQBD = async () => {
    setLoading('qbd', true);
    try {
      await api.settings.disconnectQBD();
      toast.success(tl('QuickBooks Desktop disconnected', 'QuickBooks Desktop desconectado'));
      await loadIntegrations();
    } catch {
      toast.error(tl('Failed to disconnect QuickBooks Desktop', 'No se pudo desconectar QuickBooks Desktop'));
    } finally {
      setLoading('qbd', false);
    }
  };

  const connectGmail = async () => {
    setLoading('gmail', true);
    try {
      const { url } = await api.settings.gmailConnectUrl();
      if (!isTrustedConsentUrl(url, 'accounts.google.com')) throw new Error('Untrusted consent URL');
      window.location.href = url;
    } catch {
      toast.error(tl('Could not start Google connection', 'No se pudo iniciar la conexión con Google'));
      setLoading('gmail', false);
    }
  };

  const disconnectGmail = async () => {
    setLoading('gmail', true);
    try {
      await api.settings.gmailDisconnect();
      toast.success(tl('Gmail & Google Sheets disconnected', 'Gmail y Google Sheets desconectados'));
      await loadIntegrations();
    } catch {
      toast.error(tl('Failed to disconnect Google', 'No se pudo desconectar Google'));
    } finally {
      setLoading('gmail', false);
    }
  };

  const connectOutlook = async () => {
    setLoading('outlook', true);
    try {
      const { url } = await api.settings.outlookConnectUrl();
      if (!isTrustedConsentUrl(url, 'login.microsoftonline.com')) throw new Error('Untrusted consent URL');
      window.location.href = url;
    } catch {
      toast.error(tl('Could not start Outlook connection', 'No se pudo iniciar la conexión con Outlook'));
      setLoading('outlook', false);
    }
  };

  const disconnectOutlook = async () => {
    setLoading('outlook', true);
    try {
      await api.settings.outlookDisconnect();
      toast.success(tl('Microsoft Outlook disconnected', 'Microsoft Outlook desconectado'));
      await loadIntegrations();
    } catch {
      toast.error(tl('Failed to disconnect Outlook', 'No se pudo desconectar Outlook'));
    } finally {
      setLoading('outlook', false);
    }
  };

  // ── Render ─────────────────────────────────────────────────────────────────
  const activeSection = sections.find((s) => s.id === active) ?? sections[0];
  const ActiveIcon = activeSection.icon;

  return (
    <div className="flex h-full flex-col md:flex-row bg-slate-50">
      {/* Sidebar */}
      <div className="md:w-52 flex-shrink-0 bg-white border-r border-slate-100 pt-3 md:pt-6">
        <div className="px-4 mb-4">
          <div className="flex items-center gap-2 text-slate-800">
            <SettingsIcon size={16} />
            <span className="text-sm font-bold">{t('nav.settings')}</span>
          </div>
        </div>
        <nav className="px-2 flex gap-1 overflow-x-auto md:block md:space-y-0.5" aria-label={t('settings.sectionsLabel')}>
          {sections.map((s) => {
            const Icon = s.icon;
            return (
              <button
                key={s.id}
                onClick={() => setActive(s.id)}
                className={clsx(
                  'shrink-0 md:w-full flex items-center gap-3 px-3 py-2.5 rounded-lg text-sm font-medium transition-colors text-left',
                  active === s.id
                    ? 'bg-slate-800 text-white'
                    : 'text-slate-500 hover:bg-slate-50 hover:text-slate-800',
                )}
              >
                <Icon size={14} />
                {t(s.labelKey)}
              </button>
            );
          })}
        </nav>
      </div>

      {/* Content */}
      <div className="flex-1 min-w-0 overflow-auto p-4 md:p-8">
        <div className="max-w-2xl">
          <div className="flex items-center gap-2.5 mb-6">
            <ActiveIcon size={18} className="text-slate-600" />
            <h1 className="text-lg font-bold text-slate-900">{t(activeSection.labelKey)}</h1>
          </div>

          {active === 'integrations' && (
            <div className="bg-white rounded-xl border border-slate-100 shadow-sm px-5">
              {integError ? (
                  <p role="alert" className="my-4 rounded-lg border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900">
                    {tl('Integration status unavailable. Connection states are unknown; retry before taking any action.', 'El estado de las conexiones no está disponible. Vuelva a intentarlo antes de hacer cambios.')}
                  </p>
                ) : (
                <>
                {/* QB Online */}
                <IntegrationRow
                  label="QuickBooks Online"
                  description={tl('Cloud accounting sync — reconnect if saved authorization no longer reads data', 'Contabilidad en la nube; reconecte si ya no se pueden leer los datos')}
                  connected={integrations?.quickbooks_online.connected ?? false}
                  needsReconnect={integrations?.quickbooks_online.needs_reconnect ?? false}
                  loading={integLoading || !!actionLoading['qbo']}
                  onConnect={connectQBO}
                  onDisconnect={disconnectQBO}
                  connectLabel={tl('Connect with Intuit', 'Conectar con Intuit')}
                  reconnectLabel={tl('Reconnect', 'Reconectar')}
                  canManage={role === 'owner'}
                />
                {role === 'owner' && integrations?.quickbooks_online.connected && <ARPreviewCheck />}

                {/* QB Desktop */}
                <IntegrationRow
                  label="QuickBooks Desktop"
                  description={tl('On-premise QuickBooks — guided setup connects in minutes, no technical knowledge needed', 'QuickBooks instalado en su computadora; la configuración guiada toma minutos')}
                  connected={integrations?.quickbooks_desktop.connected ?? false}
                  loading={integLoading || !!actionLoading['qbd']}
                  onConnect={() => setShowQBDModal(true)}
                  onDisconnect={disconnectQBD}
                  connectLabel={tl('Set up', 'Configurar')}
                  canManage={role === 'owner'}
                />

                {/* Gmail */}
                <IntegrationRow
                  label="Gmail"
                  description={tl('Monitor and respond to customer emails via your Google account', 'Vea y responda correos de clientes con su cuenta de Google')}
                  connected={integrations?.gmail.connected ?? false}
                  loading={integLoading || !!actionLoading['gmail']}
                  onConnect={connectGmail}
                  onDisconnect={disconnectGmail}
                  connectLabel={tl('Connect with Google', 'Conectar con Google')}
                  canManage={role === 'owner'}
                />

                {/* Google Sheets — shares Gmail token */}
                <IntegrationRow
                  label="Google Sheets"
                  description={tl('Export your inventory or customer list — uses the same Google account as Gmail', 'Exporte su inventario o lista de clientes; usa la misma cuenta de Google que Gmail')}
                  connected={integrations?.google_sheets.connected ?? false}
                  loading={integLoading || !!actionLoading['gmail']}
                  onConnect={connectGmail}
                  onDisconnect={disconnectGmail}
                  connectLabel={tl('Connect with Google', 'Conectar con Google')}
                  canManage={role === 'owner'}
                />

                {integrations?.google_sheets.connected && <GoogleSheetsExport />}

                {/* Outlook is a separate Microsoft delegated mailbox connection */}
                <IntegrationRow
                  label="Microsoft Outlook"
                  description={tl('Read, triage, and reply through a Microsoft 365 mailbox', 'Lea, ordene y responda con un buzón de Microsoft 365')}
                  connected={integrations?.outlook?.connected ?? false}
                  loading={integLoading || !!actionLoading['outlook']}
                  onConnect={connectOutlook}
                  onDisconnect={disconnectOutlook}
                  connectLabel={tl('Connect with Microsoft', 'Conectar con Microsoft')}
                  canManage={role === 'owner'}
                />
                </>
                )}

                <p className="text-xs text-slate-400 py-3">
                  {tl('AI model, database, and email delivery credentials are managed by Lion BI — you never need to enter them.', 'Lion BI administra las claves de la IA, la base de datos y el envío de correos; usted nunca tiene que escribirlas.')}
                </p>
                <p className="text-xs text-slate-500 bg-slate-50 border border-slate-200 rounded-lg p-3 mb-3">
                  {tl('Need the Windows or Mac Desktop Companion for QuickBooks Desktop?', '¿Necesita la aplicación para Windows o Mac para QuickBooks Desktop?')}{' '}
                  <button
                    type="button"
                    onClick={() => setActive('desktop')}
                    className="text-blue-600 hover:text-blue-700 font-semibold underline"
                  >
                    {tl('Open Desktop App Downloads', 'Abrir descargas')}
                  </button>
                  {role === 'owner' && (
                    <>
                      {' · '}
                      <button
                        type="button"
                        onClick={() => setActive('briefing')}
                        className="text-blue-600 hover:text-blue-700 font-semibold underline"
                      >
                        {tl('Configure Daily Morning Briefing', 'Configurar el resumen diario')}
                      </button>
                    </>
                  )}
                </p>
            </div>
          )}

          {active === 'integrations' && <BusinessConnections canManage={role === 'owner'} />}

          {active === 'desktop' && (
            <DesktopAppSection
              onOpenQBDSetup={() => setShowQBDModal(true)}
              canManageQBD={role === 'owner'}
            />
          )}
          {active === 'briefing' && role === 'owner' && (
            <BriefingSection />
          )}
          {active === 'language' && (
            <LanguageSection />
          )}
          {active === 'automation' && (
            <div className="rounded-xl border border-slate-200 bg-white p-5">
              <AutomationKillSwitch />
            </div>
          )}
          {active === 'security' && (
            <>
              <TwoFASection />
              <div className="mt-4 rounded-xl border border-slate-200 bg-white p-5"><QuietHoursSettings /></div>
            </>
          )}
          {active === 'alerts' && (
            <AlertChannelsSection />
          )}
          {active === 'industry' && role === 'owner' && (
            <IndustryPackageSection />
          )}
          {active === 'team' && role === 'owner' && (
            <TeamSection />
          )}
          {active === 'billing' && role === 'owner' && (
            <div className="rounded-xl border border-slate-200 bg-white px-5">
              <BillingStatus returnStatus={billingReturn} />
            </div>
          )}
        </div>
      </div>

      {/* QB Desktop setup modal */}
      {showQBDModal && (
        <QBDSetupModal
          onClose={() => setShowQBDModal(false)}
          onConnected={onQBDConnected}
        />
      )}
    </div>
  );
}
