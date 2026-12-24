import { useEffect, useRef, useState } from 'react';

import { Link } from 'react-router-dom';
import { ChatInterface } from '../components/chat/ChatInterface';
import { OnboardingChecklist } from '../components/onboarding/OnboardingChecklist';
import { RoleHomePanel } from '../components/workspace/RoleHomePanel';
import { LolaOrb } from '../components/lola/LolaOrb';
import { LolaGlyph } from '../components/lola/LolaGlyph';
import { LionUIIcon } from '../components/lola/LionUIIcon';
import { LolaFindings } from '../components/lola/LolaFindings';
import { WhatLolaChecked } from '../components/lola/WhatLolaChecked';
import { BRAND_LABELS } from '../lib/brand';
import { useAuth } from '../hooks/useAuth';
import { useLolaVoiceStore } from '../stores/lolaVoiceStore';
import { api, type DashboardSummary } from '../lib/api';
import { isQuickBooksNotConnected } from '../lib/quickbooks';
import { verifiedDashboardSummary } from '../lib/sourceEvidence';
import { useChatStore } from '../stores/chatStore';
import { useServerModules } from '../lib/modules';
import { currentLang, translate, useT, localeFor, type Lang, type TranslationKey } from '../lib/i18n';
import './lola-home.css';

type SpeechResult = { results: ArrayLike<ArrayLike<{ transcript: string }>> };
type BrowserSpeechRecognizer = {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  onresult: ((event: SpeechResult) => void) | null;
  onerror: (() => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
};
type SpeechBrowser = Window & {
  SpeechRecognition?: new () => BrowserSpeechRecognizer;
  webkitSpeechRecognition?: new () => BrowserSpeechRecognizer;
};

function greeting(lang: Lang = currentLang()): string {
  const hour = new Date().getHours();
  return translate(lang, hour < 12 ? 'home.goodMorning' : hour < 17 ? 'home.goodAfternoon' : 'home.goodEvening');
}

function welcomeText(quality: 'ready' | 'missing' | 'unknown', lang: Lang = currentLang()): string {
  const intro = translate(lang, quality === 'ready'
    ? 'home.introReady'
    : quality === 'missing'
      ? 'home.introMissing'
      : 'home.introUnknown');
  return `${greeting(lang)}. ${intro}`;
}

const workspaces = [
  { label: 'home.ws.finance', to: '/finance', roles: ['owner', 'manager', 'finance_controller', 'ar_specialist', 'ap_specialist', 'pricing_billbacks', 'accounting'] },
  { label: 'home.ws.accounts', to: '/accounts', roles: ['owner', 'manager', 'back_office'] },
  { label: 'home.ws.inventory', to: '/inventory', roles: ['owner', 'manager', 'sales_rep', 'back_office', 'warehouse'] },
  { label: 'home.ws.logistics', to: '/logistics', roles: ['owner', 'manager', 'back_office', 'warehouse'], module: 'logistics' },
  { label: 'home.ws.compliance', to: '/compliance', roles: ['owner', 'manager', 'compliance'], module: 'compliance' },
  { label: 'home.ws.insights', to: '/insights', roles: ['owner', 'manager', 'sales_rep', 'back_office', 'pricing_billbacks'] },
] as const satisfies readonly { label: TranslationKey; to: string; roles: readonly string[]; module?: string }[];

export function LolaHome() {
  const { role, hasPermission, canAccessChat, canApprove } = useAuth();
  const { t, lang } = useT();
  const { modules } = useServerModules();
  const canReadSnapshot = hasPermission('view_dashboard');
  const canSeeInventory = hasPermission('view_inventory') || hasPermission('view_all');
  const canSeeAccounts = hasPermission('view_customers') || hasPermission('view_all');
  const [name, setName] = useState<string | null>(null);
  const [userId, setUserId] = useState<string | null>(null);
  const [preferenceKey, setPreferenceKey] = useState<string | null>(null);
  const [voiceGreeting, setVoiceGreeting] = useState(false);
  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [needsQuickBooks, setNeedsQuickBooks] = useState(false);
  const [snapshotLoading, setSnapshotLoading] = useState(canReadSnapshot);
  const [prompt, setPrompt] = useState('');
  const [conversationActive, setConversationActive] = useState(false);
  const [historyRequested, setHistoryRequested] = useState(false);
  const [listening, setListening] = useState(false);
  const [micError, setMicError] = useState('');
  const greetingAttempted = useRef(false);
  const recognitionRef = useRef<BrowserSpeechRecognizer | null>(null);
  const chatBusy = useChatStore((state) => state.isStreaming);
  const sendMessage = useChatStore((state) => state.sendMessage);
  const beginContext = useChatStore((state) => state.beginContext);
  const speak = useLolaVoiceStore((state) => state.speak);
  const stopSpeaking = useLolaVoiceStore((state) => state.stop);
  const voiceStatus = useLolaVoiceStore((state) => state.status);
  const voiceLevel = useLolaVoiceStore((state) => state.outputLevel);

  // Privacy: preference keys are derived from the authenticated account, never
  // shared across users on the same browser. No key = session-only/off by default.
  useEffect(() => {
    let cancelled = false;
    void api.get<{ id?: string; full_name?: string; name?: string }>('/auth/me')
      .then((user) => {
        if (cancelled) return;
        setName(user.full_name?.trim() || user.name?.trim() || null);
        if (user.id) {
          setUserId(user.id);
          const key = `lionbi:lola:voice-greeting:${user.id}`;
          setPreferenceKey(key);
          setVoiceGreeting(localStorage.getItem(key) === 'on');
        }
      }).catch(() => { /* A failed profile read is not consent to auto-play audio. */ });
    return () => { cancelled = true; };
  }, []);

  useEffect(() => {
    if (!canReadSnapshot) {
      setSnapshotLoading(false);
      return;
    }
    let cancelled = false;
    api.dashboard.summary().then((value) => {
      if (!cancelled) setSummary(verifiedDashboardSummary(value));
    }).catch((error: unknown) => {
      if (cancelled) return;
      setSummary(null);
      setNeedsQuickBooks(isQuickBooksNotConnected(error));
    }).finally(() => {
      if (!cancelled) setSnapshotLoading(false);
    });
    return () => { cancelled = true; };
  }, [canReadSnapshot]);

  // Enabled users receive a short, non-sensitive welcome. Browsers may block
  // automatic speech until the user interacts; no microphone starts on login.
  useEffect(() => {
    if (!preferenceKey || snapshotLoading || !voiceGreeting || greetingAttempted.current) return;
    greetingAttempted.current = true;
    speak(welcomeText(summary ? 'ready' : canReadSnapshot ? 'missing' : 'unknown', lang), { lang });
  }, [lang, preferenceKey, snapshotLoading, voiceGreeting, summary, canReadSnapshot, speak]);

  useEffect(() => () => {
    try { recognitionRef.current?.stop(); } catch { /* recognition may already be stopped */ }
    stopSpeaking();
  }, [stopSpeaking]);


  const toggleGreeting = () => {
    const next = !voiceGreeting;
    setVoiceGreeting(next);
    if (preferenceKey) localStorage.setItem(preferenceKey, next ? 'on' : 'off');
    if (!next) stopSpeaking();
    if (next) {
      greetingAttempted.current = true;
      speak(welcomeText(summary ? 'ready' : canReadSnapshot ? 'missing' : 'unknown'));
    }
  };

  const submit = (text: string) => {
    const cleaned = text.trim();
    if (!canAccessChat || !cleaned || chatBusy) return;
    setPrompt('');
    beginContext({ workspace: 'home' });
    setHistoryRequested(false);
    setConversationActive(true);
    void sendMessage(cleaned);
  };

  const toggleMicrophone = () => {
    setMicError('');
    if (listening && recognitionRef.current) {
      recognitionRef.current.stop();
      setListening(false);
      return;
    }
    const browser = window as SpeechBrowser;
    const Recognition = browser.SpeechRecognition ?? browser.webkitSpeechRecognition;
    if (!Recognition) {
      setMicError(t('home.micUnsupported'));
      return;
    }
    stopSpeaking();
    const recognition = new Recognition();
    recognitionRef.current = recognition;
    recognition.lang = localeFor(lang);
    recognition.continuous = false;
    recognition.interimResults = false;
    recognition.onresult = (event) => {
      const transcript = event.results[0]?.[0]?.transcript;
      if (transcript) setPrompt((previous) => previous ? `${previous} ${transcript}` : transcript);
    };
    recognition.onerror = () => {
      setListening(false);
      setMicError(t('home.micDenied'));
    };
    recognition.onend = () => setListening(false);
    try {
      recognition.start();
      setListening(true);
    } catch {
      setListening(false);
      setMicError(t('home.micFailed'));
    }
  };

  const freshness = summary?.generated_at ? new Date(summary.generated_at).toLocaleString(localeFor(lang)) : null;
  const stale = summary?.snapshot_stale !== false;
  const availableWorkspaces = workspaces.filter((item) =>
    (item.roles as readonly string[]).includes(role)
    && (!('module' in item) || modules[item.module]));
  const firstName = name?.split(/\s+/)[0];

  const tiles: Array<{ label: string; value: string; detail: string; link: string }> = [];
  if (canApprove && canReadSnapshot) tiles.push({
    label: t('home.tile.approvals'),
    value: summary?.pending_actions == null ? '—' : String(summary.pending_actions),
    detail: summary?.pending_actions == null ? t('home.notVerified') : t('home.fromSnapshot'),
    link: '/inbox',
  });
  if (canSeeInventory && canReadSnapshot) tiles.push({
    label: t('home.tile.inventory'),
    value: summary ? String(summary.inventory_alerts.length) : '—',
    detail: summary ? t('home.fromSnapshot') : t('home.notVerified'),
    link: '/inventory',
  });
  if (canSeeAccounts && canReadSnapshot) tiles.push({
    label: t('home.tile.accounts'),
    value: summary?.accounts ? String(summary.accounts.at_risk + summary.accounts.dormant) : '—',
    detail: summary?.accounts ? t('home.atRiskDormant') : t('home.notVerified'),
    link: '/accounts',
  });

  return (
    <div className="lola-home">
      <header className="lola-home__header">
        <div className="lola-home__brand" aria-label={t('home.brandRegion')}>
          <LolaGlyph size={28} className="lola-home__nameplate-glyph" />
          <span className="lola-home__nameplate">
            <strong>LOLA</strong>
            <small>{lang === 'en' ? 'YOUR INTELLIGENCE PARTNER' : t('home.partner')}</small>
          </span>
        </div>
        <div className="lola-home__header-actions">
          <span className="lola-home__private"><LionUIIcon kind="compliance" size={14} /> {t('home.accessLevel', { role: t(`role.${role}` as TranslationKey) })}</span>
          <button className="lola-home__voice-toggle" type="button" aria-label={voiceGreeting ? t('home.voiceGreetingOn') : t('home.voiceGreetingOff')} aria-pressed={voiceGreeting} onClick={toggleGreeting}>
            {voiceGreeting ? <LionUIIcon kind="voice" size={16} /> : <LionUIIcon kind="voice-off" size={16} />}
            <span>{lang === 'en' ? BRAND_LABELS.voiceGreeting : t('home.voiceGreeting')}</span>
            <span className={`lola-home__switch ${voiceGreeting ? 'lola-home__switch--on' : ''}`} aria-hidden="true"><i /></span>
          </button>
        </div>
      </header>

      {conversationActive && canAccessChat ? (
        <main className="lola-home__conversation" aria-label={t('home.conversationRegion')}>
          <div className="lola-home__conversation-content">
            <ChatInterface context={{ workspace: 'home' }} initialHistoryOpen={historyRequested}
              onBack={() => { setHistoryRequested(false); setConversationActive(false); }} />
          </div>
        </main>
      ) : (
      <div className="lola-home__scroll">
        <div className="lola-home__inner">
          <section className="lola-home__hero" aria-labelledby="lola-hero-title">
            <div className="lola-home__eyebrow"><span /> {t('home.eyebrow')}</div>
            <LolaOrb
              state={listening ? 'listening' : voiceStatus === 'speaking' ? 'speaking' : chatBusy ? 'thinking' : undefined}
              audioLevel={listening ? 0 : voiceLevel}
              micEnabled={listening}
              onActivate={canAccessChat ? () => { setHistoryRequested(false); setConversationActive(true); } : undefined}
            />
            <h1 id="lola-hero-title">{greeting(lang)}{firstName ? `, ${firstName}` : ''}<span className="lola-home__period">.</span></h1>
            <p className="lola-home__hero-lead">{t('home.lead')}</p>

            {canAccessChat ? (
              <>
                <form className="lola-home__composer" onSubmit={(event) => { event.preventDefault(); submit(prompt); }}>
                  <LolaGlyph size={20} className="lola-home__composer-spark" />
                  <label className="sr-only" htmlFor="lola-question">{t('home.askLola')}</label>
                  <input id="lola-question" value={prompt} onChange={(event) => setPrompt(event.target.value)}
                    placeholder={t('home.askPlaceholder')}
                    autoComplete="off" disabled={chatBusy} maxLength={4000} />
                  <button type="button" aria-label={listening ? t('home.stopDictation') : t('home.startDictation')} aria-pressed={listening}
                    className={`lola-home__mic ${listening ? 'lola-home__mic--active' : ''}`}
                    onClick={toggleMicrophone}>{listening ? <LionUIIcon kind="microphone-off" size={19} /> : <LionUIIcon kind="microphone" size={19} />}</button>
                  <button type="submit" className="lola-home__send" aria-label={t('home.send')} disabled={!prompt.trim() || chatBusy}><LionUIIcon kind="arrow" size={19} /></button>
                </form>
                <div className="lola-home__history-link">
                  <button type="button" onClick={() => { setHistoryRequested(true); setConversationActive(true); }}>
                    <LionUIIcon kind="history" size={16} /> {t('home.pastConversations')}
                  </button>
                  <span>{t('home.autosave')}</span>
                </div>
                {micError && <p className="lola-home__hint" role="status">{micError}</p>}
                <div className="lola-home__suggestions" aria-label={t('home.suggestionsRegion')}>
                  {[t('home.suggest1'), t('home.suggest2'), t('home.suggest3')].map((question) => (
                    <button key={question} type="button" onClick={() => submit(question)} disabled={chatBusy}>
                      {question} <LionUIIcon kind="chevron" size={13} />
                    </button>
                  ))}
                </div>
              </>
            ) : (
              <div className="lola-home__restricted" role="status">
                {t('home.restricted')}
              </div>
            )}
          </section>

          {role === 'owner' && <OnboardingChecklist userId={userId} />}

          {(role === 'owner' || role === 'manager') && (
            <section className="grid gap-3 md:grid-cols-2" aria-label="Lola findings and checks">
              <LolaFindings />
              <WhatLolaChecked />
            </section>
          )}
          {hasPermission('use_team_workspace') && <RoleHomePanel />}

          <section className="lola-home__overview" aria-labelledby="lola-overview-title">
            <div className="lola-home__section-heading">
              <div>
                <p className="lola-home__section-kicker">{t('home.atAGlance')}</p>
                <h2 id="lola-overview-title">{t('home.inFocus')}</h2>
              </div>
              {canReadSnapshot && <Link to="/dashboard" className="lola-home__subtle-link">{t('home.openDashboard')} <LionUIIcon kind="arrow" size={15} /></Link>}
            </div>

            {canReadSnapshot && (
              <div className="lola-home__source-line" role="status">
                {snapshotLoading ? t('home.checkingSnapshot') : summary
                  ? `${t('home.snapshotLine', { time: freshness ?? t('home.timeUnavailable') })} ${stale ? t('home.staleNote') : t('home.currentNote')}`
                  : needsQuickBooks ? t('quickbooks.notConnectedTitle') : t('home.snapshotUnavailable')}
              </div>
            )}
            {tiles.length > 0 && <div className="lola-home__stat-grid">
              {tiles.map((tile) => (
                <Link to={tile.link} key={tile.label} className="lola-home__stat">
                  <span className="lola-home__stat-label">{tile.label} <LionUIIcon kind="arrow" size={14} /></span>
                  <strong>{tile.value}</strong>
                  <span className="lola-home__stat-detail">{tile.detail}</span>
                </Link>
              ))}
            </div>}

            <div className="lola-home__action-panel">
              <div className="lola-home__action-icon"><LionUIIcon kind="notification" size={20} /></div>
              <div className="lola-home__action-copy">
                <h3>{t('home.execBriefing')}</h3>
                <p>{canReadSnapshot
                  ? summary ? t('home.briefingReady')
                    : t('home.briefingWaiting')
                  : t('home.briefingNoAccess')}</p>
              </div>
              {canReadSnapshot && <Link to="/dashboard" className="lola-home__action-link">{t('home.viewBriefing')} <LionUIIcon kind="arrow" size={16} /></Link>}
            </div>
          </section>

          <section className="lola-home__workspaces" aria-labelledby="lola-workspaces-title">
            <div className="lola-home__section-heading">
              <div>
                <p className="lola-home__section-kicker">{t('home.yourWorkspace')}</p>
                <h2 id="lola-workspaces-title">{t('home.explore')}</h2>
              </div>
            </div>
            <div className="lola-home__workspaces-grid">
              {availableWorkspaces.map((item) => (
                <Link key={item.to} to={item.to}>{t(item.label)}<LionUIIcon kind="arrow" size={15} /></Link>
              ))}
            </div>
          </section>
          <footer className="lola-home__footer">LION BI <span>·</span> {t('home.footer')}</footer>
        </div>
      </div>
      )}

    </div>
  );
}
