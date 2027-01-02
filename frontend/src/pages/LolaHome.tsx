import { LolaAssignments } from '../components/lola/LolaAssignments';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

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
import { useDictation } from '../hooks/useDictation';
import { useLolaVoiceStore } from '../stores/lolaVoiceStore';
import { api, type DashboardSummary } from '../lib/api';
import { clearViewCache, readViewCache, writeViewCache } from '../lib/viewCache';
import { isQuickBooksNotConnected } from '../lib/quickbooks';
import { verifiedDashboardSummary } from '../lib/sourceEvidence';
import { useChatStore } from '../stores/chatStore';
import { currentLang, tl, translate, useT, localeFor, type Lang } from '../lib/i18n';
import { PeriodPicker } from '../components/ui/PeriodPicker';
import { PAST, usePeriod } from '../lib/period';
import { homeKind, useFigures, usePeriodFigures } from './home/figures';
import { RepTop } from './home/RepTop';
import { Freshness, TodayBody, TodayHeadline, type MailCount } from './home/RoleToday';
import './lola-home.css';

const HOME_PERIODS = ['mtd', 'next_month', ...PAST.filter((id) => id !== 'mtd')] as const;

/** Wait between checks, and how many: about 90 seconds in all. */
const REFRESH_WAIT_MS = 3000;
const REFRESH_ATTEMPTS = 30;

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

/** Emails that need an answer, checked every five minutes. Undefined: still reading. Null: could not be read. */
function useMailCount(on: boolean): MailCount | null | undefined {
  const [brief, setBrief] = useState<MailCount | null>();
  useEffect(() => {
    if (!on) return undefined;
    let active = true;
    async function check() {
      try {
        const result = await api.get<MailCount>('/api/communications/center/summary');
        if (active) setBrief(result && Number.isInteger(result.open) ? result : null);
      } catch {
        if (active) setBrief(null);
      }
    }
    void check();
    const timer = window.setInterval(() => void check(), 300000);
    return () => { active = false; window.clearInterval(timer); };
  }, [on]);
  return brief;
}

export function LolaHome() {
  const { role, hasPermission, canAccessChat, canApprove } = useAuth();
  const { t, lang } = useT();
  const canReadSnapshot = hasPermission('view_dashboard');
  const canSeeInventory = hasPermission('view_inventory') || hasPermission('view_all');
  const canSeeAccounts = hasPermission('view_customers') || hasPermission('view_all');
  const [name, setName] = useState<string | null>(null);
  const [userId, setUserId] = useState<string | null>(null);
  const [preferenceKey, setPreferenceKey] = useState<string | null>(null);
  const [voiceGreeting, setVoiceGreeting] = useState(false);
  const cachedSummary = canReadSnapshot ? readViewCache<DashboardSummary>('home:summary') : null;
  const [summary, setSummary] = useState<DashboardSummary | null>(() => cachedSummary);
  const [needsQuickBooks, setNeedsQuickBooks] = useState(false);
  const [snapshotLoading, setSnapshotLoading] = useState(() => canReadSnapshot && cachedSummary === null);
  const [moreOpen, setMoreOpen] = useState(false);
  const kind = homeKind(role);
  const base = useFigures(role);
  const [period, setPeriod] = usePeriod('mtd', HOME_PERIODS);
  const chosen = usePeriodFigures(kind === 'owner', period);
  // What needs doing and today's balances stay; only the figures of a period change.
  const figures = useMemo(() => ({ ...base.figures, ...chosen.figures }), [base.figures, chosen.figures]);
  const reload = () => { base.reload(); chosen.reload(); };
  const mail = useMailCount(kind === 'owner');
  const [prompt, setPrompt] = useState('');
  const [conversationActive, setConversationActive] = useState(false);
  const [historyRequested, setHistoryRequested] = useState(false);
  const greetingAttempted = useRef(false);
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

  const [refreshing, setRefreshing] = useState(false);
  const [refreshNote, setRefreshNote] = useState<string | null>(null);
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);

  // The refresh runs in the background, so wait for a summary with a new time.
  const refreshNow = async () => {
    if (refreshing) return;
    const before = summary?.generated_at ?? null;
    setRefreshing(true);
    setRefreshNote(null);
    try {
      await api.dashboard.refresh();
      for (let attempt = 0; attempt < REFRESH_ATTEMPTS && mounted.current; attempt += 1) {
        await new Promise((resolve) => window.setTimeout(resolve, REFRESH_WAIT_MS));
        const next = await api.dashboard.summary().then(verifiedDashboardSummary).catch(() => null);
        if (!mounted.current) return;
        if (next?.generated_at && next.generated_at !== before) {
          writeViewCache('home:summary', next);
          setSummary(next);
          setRefreshNote(tl('Updated just now.', 'Actualizado ahora mismo.'));
          return;
        }
      }
      if (mounted.current) setRefreshNote(tl('Still updating. The new numbers will show here in a few minutes.',
        'Todavía se está actualizando. Los números nuevos aparecerán aquí en unos minutos.'));
    } catch {
      if (mounted.current) setRefreshNote(tl('The numbers could not be updated. Please try again in a few minutes.',
        'No se pudieron actualizar los números. Intente de nuevo en unos minutos.'));
    } finally {
      if (mounted.current) setRefreshing(false);
    }
  };

  useEffect(() => {
    if (!canReadSnapshot) {
      setSnapshotLoading(false);
      return;
    }
    let cancelled = false;
    api.dashboard.summary().then((value) => {
      const verified = verifiedDashboardSummary(value);
      if (verified) writeViewCache('home:summary', verified);
      else clearViewCache('home:summary');
      if (!cancelled) setSummary(verified);
    }).catch((error: unknown) => {
      clearViewCache('home:summary');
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

  useEffect(() => () => stopSpeaking(), [stopSpeaking]);

  const addDictation = useCallback((text: string) => setPrompt((previous) => previous ? `${previous} ${text}` : text), []);
  const { listening, micError, toggle: toggleMicrophone } = useDictation(addDictation, stopSpeaking);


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

  const freshness = summary?.generated_at ? new Date(summary.generated_at).toLocaleString(localeFor(lang)) : null;
  const stale = summary?.snapshot_stale !== false;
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
    // Zero alerts means nothing when the products were never checked.
    value: summary && (summary.inventory_alerts.length > 0 || summary.inventory_unassessed === 0)
      ? String(summary.inventory_alerts.length) : '—',
    detail: !summary ? t('home.notVerified')
      : summary.inventory_unassessed ? tl(
        `${summary.inventory_unassessed} not checked yet: no sales rate`,
        `${summary.inventory_unassessed} sin revisar: falta el ritmo de ventas`)
        : summary.inventory_unassessed === null ? t('home.notVerified') : t('home.fromSnapshot'),
    link: '/inventory',
  });
  if (canSeeAccounts && canReadSnapshot) tiles.push({
    label: t('home.tile.accounts'),
    value: summary?.accounts ? String(summary.accounts.at_risk + summary.accounts.dormant) : '—',
    detail: summary?.accounts ? t('home.atRiskDormant') : t('home.notVerified'),
    link: '/accounts',
  });

  const sourceLine = (
    <div className="lola-home__source-line" role="status">
      {snapshotLoading ? t('home.checkingSnapshot') : summary
        ? `${t('home.snapshotLine', { time: freshness ?? t('home.timeUnavailable') })} ${stale ? t('home.staleNote') : t('home.currentNote')}`
        : needsQuickBooks ? t('quickbooks.notConnectedTitle') : t('home.snapshotUnavailable')}
      {!snapshotLoading && !needsQuickBooks && hasPermission('run_reports') && <>{' '}
        <button type="button" className="lola-home__refresh" onClick={() => void refreshNow()} disabled={refreshing}>
          {refreshing ? tl('Updating…', 'Actualizando…') : tl('Refresh now', 'Actualizar ahora')}
        </button></>}
      {refreshNote && <span> {refreshNote}</span>}
    </div>
  );

  return (
    <div className={`lola-home ${kind ? 'lola-home--today' : ''}`}>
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
            <div className="lola-home__top">
              <div className="lola-home__greeting">
                <LolaOrb
                  state={listening ? 'listening' : voiceStatus === 'speaking' ? 'speaking' : chatBusy ? 'thinking' : undefined}
                  audioLevel={listening ? 0 : voiceLevel}
                  micEnabled={listening}
                  onActivate={canAccessChat ? () => { setHistoryRequested(false); setConversationActive(true); } : undefined}
                />
                <div>
                  <h1 id="lola-hero-title">{greeting(lang)}{firstName ? `, ${firstName}` : ''}</h1>
                  <p className="lola-home__hero-lead">{t('home.lead')}</p>
                </div>
              </div>
              <button className="lola-home__voice-toggle" type="button" aria-label={voiceGreeting ? t('home.voiceGreetingOn') : t('home.voiceGreetingOff')} aria-pressed={voiceGreeting} onClick={toggleGreeting}>
                {voiceGreeting ? <LionUIIcon kind="voice" size={16} /> : <LionUIIcon kind="voice-off" size={16} />}
                <span>{lang === 'en' ? BRAND_LABELS.voiceGreeting : t('home.voiceGreeting')}</span>
                <span className={`lola-home__switch ${voiceGreeting ? 'lola-home__switch--on' : ''}`} aria-hidden="true"><i /></span>
              </button>
            </div>
            {kind && <Freshness figures={figures} reload={reload} />}
            {kind === 'rep' && <RepTop figures={figures} />}
            {kind === 'owner' && <div className="mt-5"><PeriodPicker value={period} onChange={setPeriod} options={HOME_PERIODS} /></div>}
            {kind && <TodayHeadline kind={kind} role={role} figures={figures} reload={reload} period={period} />}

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
                {micError && <p className="lola-home__hint" role="status">{micError}</p>}
                <div className="lola-home__suggestions" aria-label={t('home.suggestionsRegion')}>
                  {[t('home.suggest1'), t('home.suggest2'), t('home.suggest3')].map((question) => (
                    <button key={question} type="button" onClick={() => submit(question)} disabled={chatBusy}>
                      {question}
                    </button>
                  ))}
                  <button type="button" className="lola-home__past" title={t('home.autosave')}
                    onClick={() => { setHistoryRequested(true); setConversationActive(true); }}>
                    <LionUIIcon kind="history" size={15} /> {t('home.pastConversations')}
                  </button>
                </div>
              </>
            ) : !kind && (
              <div className="lola-home__restricted" role="status">
                {t('home.restricted')}
              </div>
            )}
          </section>

          {kind && <TodayBody kind={kind} period={period} figures={figures} mail={mail} summary={kind === 'owner' ? summary : null}
            summaryMissing={kind === 'owner' && !snapshotLoading && !summary
              ? sourceLine : null} />}
          {kind === 'owner' && canReadSnapshot && !snapshotLoading && summary && sourceLine}

          {!kind && canReadSnapshot && <section className="lola-home__overview" aria-labelledby="lola-overview-title">
            <div className="lola-home__section-heading">
              <h2 id="lola-overview-title">{t('home.atAGlance')}</h2>
              <Link to="/dashboard" className="lola-home__subtle-link">{t('home.openDashboard')} <LionUIIcon kind="arrow" size={15} /></Link>
            </div>

            {sourceLine}
            {tiles.length > 0 && <div className="lola-home__stat-grid">
              {tiles.map((tile) => (
                <Link to={tile.link} key={tile.label} className="lola-home__stat">
                  <span className="lola-home__stat-label">{tile.label} <LionUIIcon kind="arrow" size={14} /></span>
                  <strong>{tile.value}</strong>
                  <span className="lola-home__stat-detail">{tile.detail}</span>
                </Link>
              ))}
            </div>}
          </section>}

          {(role === 'owner' || role === 'manager') && <LolaAssignments key={userId} />}
          {role === 'owner' && <OnboardingChecklist userId={userId} />}

          {kind === 'owner' && <div className="mb-4"><LolaFindings /></div>}
          {kind && hasPermission('use_team_workspace') ? (
            // Opened by the person, so what is inside is only read when it is wanted.
            <details className="today__more" onToggle={(event) => setMoreOpen(event.currentTarget.open)}>
              <summary>{tl('Show more', 'Ver más')}</summary>
              {moreOpen && <>
                {canReadSnapshot && <Link to="/dashboard" className="lola-home__subtle-link">{t('home.openDashboard')} <LionUIIcon kind="arrow" size={15} /></Link>}
                {kind === 'owner' && <div className="my-4"><WhatLolaChecked /></div>}
                <RoleHomePanel />
              </>}
            </details>
          ) : hasPermission('use_team_workspace') && <RoleHomePanel />}
        </div>
      </div>
      )}

    </div>
  );
}
