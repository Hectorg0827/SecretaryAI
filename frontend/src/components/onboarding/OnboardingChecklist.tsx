import { useCallback, useEffect, useState } from 'react';
import { deviceTimeZone } from '../../lib/timeZones';
import { Link } from 'react-router-dom';
import { CheckCircle2, Circle, Download, ExternalLink, Loader2, Sparkles } from 'lucide-react';
import toast from 'react-hot-toast';
import {
  api,
  type DesktopDownloadLinks,
  type OnboardingStatusResponse,
} from '../../lib/api';
import { safeExternalHref } from '../../lib/safeUrl';

export const DEFAULT_DESKTOP_DOWNLOADS: DesktopDownloadLinks = {
  version: '1.0.6',
  release_page: 'https://github.com/Hectorg0827/SecretaryAI/releases/tag/v1.0.6',
  windows_exe:
    'https://github.com/Hectorg0827/SecretaryAI/releases/download/v1.0.6/SecretaryAI_1.0.6_x64-setup.exe',
  windows_msi:
    'https://github.com/Hectorg0827/SecretaryAI/releases/download/v1.0.6/SecretaryAI_1.0.6_x64_en-US.msi',
  mac_apple_silicon_dmg:
    'https://github.com/Hectorg0827/SecretaryAI/releases/download/v1.0.6/SecretaryAI_1.0.6_aarch64.dmg',
  mac_intel_dmg:
    'https://github.com/Hectorg0827/SecretaryAI/releases/download/v1.0.6/SecretaryAI_1.0.6_x64.dmg',
};

export function detectUserOS(userAgent?: string): 'windows' | 'mac' | 'other' {
  const ua = (userAgent ?? (typeof navigator !== 'undefined' ? navigator.userAgent : '')).toLowerCase();
  if (ua.includes('win')) return 'windows';
  if (ua.includes('mac') && !ua.includes('iphone') && !ua.includes('ipad')) return 'mac';
  return 'other';
}

function isTrustedIntuitUrl(rawUrl: string): boolean {
  try {
    const parsed = new URL(rawUrl);
    return (
      parsed.protocol === 'https:' &&
      parsed.hostname === 'appcenter.intuit.com' &&
      !parsed.username &&
      !parsed.password
    );
  } catch {
    return false;
  }
}

export function OnboardingChecklist({ userId }: { userId: string | null }) {
  const [status, setStatus] = useState<OnboardingStatusResponse | null>(null);
  const [dismissed, setDismissed] = useState(false);
  const [soloMode, setSoloMode] = useState(false);
  const [connectingQbo, setConnectingQbo] = useState(false);
  const [savingBriefing, setSavingBriefing] = useState(false);
  const [briefingLang, setBriefingLang] = useState('English');
  const [showDownloads, setShowDownloads] = useState(false);

  const dismissKey = userId ? `lionbi:onboarding:dismissed:${userId}` : null;
  const soloKey = userId ? `lionbi:onboarding:solo:${userId}` : null;

  useEffect(() => {
    if (dismissKey) setDismissed(localStorage.getItem(dismissKey) === '1');
    if (soloKey) setSoloMode(localStorage.getItem(soloKey) === '1');
  }, [dismissKey, soloKey]);

  const loadStatus = useCallback(async () => {
    try {
      const res = await api.get<OnboardingStatusResponse>('/api/settings/onboarding');
      if (res && typeof res.completed_steps === 'number' && Array.isArray(res.steps)) {
        setStatus(res);
        setBriefingLang(res.preferred_language === 'Spanish' ? 'Spanish' : 'English');
      }
    } catch {
      // Fail quietly so Home remains uncluttered if the endpoint is unavailable.
    }
  }, []);

  useEffect(() => {
    void loadStatus();
  }, [loadStatus]);

  if (!status || !Array.isArray(status.steps) || status.steps.length === 0) {
    return null;
  }

  const effectiveSteps = status.steps.map((step) =>
    step.id === 'team' && soloMode
      ? { ...step, completed: true, detail: 'Working solo (you can invite team members anytime)' }
      : step,
  );
  const completedCount = effectiveSteps.filter((s) => s.completed).length;
  const totalCount = effectiveSteps.length;
  const allDone = completedCount === totalCount;

  if (allDone) {
    return null;
  }

  const setGuideDismissed = (next: boolean) => {
    setDismissed(next);
    if (dismissKey) {
      if (next) localStorage.setItem(dismissKey, '1');
      else localStorage.removeItem(dismissKey);
    }
  };

  if (dismissed) {
    return (
      <div className="lola-onboarding-collapsed" role="region" aria-label="Quick setup shortcut">
        <span>
          Quick setup: <strong>{completedCount} of {totalCount}</strong> steps done
        </span>
        <button type="button" onClick={() => setGuideDismissed(false)}>
          Continue 3-minute setup
        </button>
      </div>
    );
  }

  const handleConnectQBO = async () => {
    setConnectingQbo(true);
    try {
      const res = await api.get<{ url: string }>('/auth/qbo/connect-url');
      if (!res?.url || !isTrustedIntuitUrl(res.url)) {
        throw new Error('Could not open QuickBooks Online sign-in');
      }
      window.location.href = res.url;
    } catch {
      toast.error('Could not start QuickBooks Online sign-in. Open Settings → Integrations to retry.');
      setConnectingQbo(false);
    }
  };

  const targetEmail = (status.alert_email || status.owner_email || '').trim();

  const handleOneClickBriefing = async () => {
    if (!targetEmail) {
      window.location.href = '/settings?tab=briefing';
      return;
    }
    setSavingBriefing(true);
    const zone = deviceTimeZone();
    try {
      await api.patch('/api/settings/', {
        morning_briefing_enabled: true,
        alert_email: targetEmail,
        preferred_language: briefingLang,
        ...(zone ? { timezone: zone } : {}),
      });
      toast.success(`Daily morning briefing turned on for ${targetEmail}!`);
      await loadStatus();
    } catch {
      toast.error('Could not save briefing email. Please try again.');
    } finally {
      setSavingBriefing(false);
    }
  };

  const handleMarkSolo = () => {
    setSoloMode(true);
    if (soloKey) localStorage.setItem(soloKey, '1');
    toast.success('Marked as solo workspace — you can invite staff anytime in Settings → Team.');
  };

  const downloads = status.desktop_downloads ?? DEFAULT_DESKTOP_DOWNLOADS;
  const userOS = detectUserOS();
  const pct = Math.round((completedCount / totalCount) * 100);
  const winExe = safeExternalHref(downloads.windows_exe);
  const macArm = safeExternalHref(downloads.mac_apple_silicon_dmg);
  const macIntel = safeExternalHref(downloads.mac_intel_dmg);

  return (
    <section className="lola-onboarding" aria-labelledby="lola-onboarding-title">
      <div className="lola-onboarding__top">
        <div className="lola-onboarding__title-wrap">
          <p className="lola-onboarding__kicker">
            <Sparkles size={13} /> EASY 3-MINUTE SETUP GUIDE
          </p>
          <h2 id="lola-onboarding-title">
            Let&apos;s connect your business — step by step, no tech skills needed.
          </h2>
          <p className="lola-onboarding__subtitle">
            Complete the steps below at your own pace. Lola handles all the heavy lifting automatically.
          </p>
        </div>
        <div className="lola-onboarding__progress-meta">
          <span>
            <strong>{completedCount} of {totalCount}</strong> complete ({pct}%)
          </span>
          <button
            type="button"
            className="lola-onboarding__hide"
            onClick={() => setGuideDismissed(true)}
          >
            Hide for now
          </button>
        </div>
      </div>

      <div className="lola-onboarding__bar" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
        <div className="lola-onboarding__bar-fill" style={{ width: `${pct}%` }} />
      </div>

      <div className="lola-onboarding__steps">
        {effectiveSteps.map((step, idx) => (
          <div
            key={step.id}
            className={`lola-onboarding__step ${step.completed ? 'lola-onboarding__step--done' : ''}`}
          >
            <div className="lola-onboarding__step-icon" aria-hidden="true">
              {step.completed ? (
                <CheckCircle2 size={20} className="lola-onboarding__icon-done" />
              ) : (
                <Circle size={20} className="lola-onboarding__icon-todo" />
              )}
            </div>

            <div className="lola-onboarding__step-body">
              <div className="lola-onboarding__step-header">
                <h3>
                  Step {idx + 1}: {step.title}
                </h3>
                <span className="lola-onboarding__badge">
                  {step.completed ? 'Done' : 'Next step'}
                </span>
              </div>
              <p className="lola-onboarding__desc">{step.description}</p>
              <p className="lola-onboarding__detail">{step.detail}</p>

              {!step.completed && step.id === 'accounting' && (
                <div className="lola-onboarding__actions">
                  <button
                    type="button"
                    className="lola-onboarding__btn lola-onboarding__btn--primary"
                    onClick={handleConnectQBO}
                    disabled={connectingQbo}
                  >
                    {connectingQbo ? <Loader2 size={14} className="animate-spin" /> : <ExternalLink size={14} />}
                    Connect QuickBooks Online (1 Click)
                  </button>
                  <Link
                    to="/settings?tab=integrations&setup=qbd"
                    className="lola-onboarding__btn lola-onboarding__btn--secondary"
                  >
                    Connect QuickBooks Desktop
                  </Link>
                  <button
                    type="button"
                    className="lola-onboarding__btn lola-onboarding__btn--ghost"
                    onClick={() => setShowDownloads((v) => !v)}
                  >
                    <Download size={14} />
                    {showDownloads ? 'Hide Desktop App downloads' : 'Download Desktop App (Windows / Mac)'}
                  </button>

                  {showDownloads && (
                    <div className="lola-onboarding__downloads">
                      <p className="lola-onboarding__downloads-lead">
                        <strong>Optional Desktop Companion App (v{downloads.version})</strong> — ideal for
                        QuickBooks Desktop users on Windows or quick desktop access on Mac:
                      </p>
                      <div className="lola-onboarding__downloads-row">
                        {winExe && (
                          <a
                            href={winExe}
                            target="_blank"
                            rel="noopener noreferrer"
                            className={`lola-onboarding__btn ${
                              userOS === 'windows' ? 'lola-onboarding__btn--primary' : 'lola-onboarding__btn--secondary'
                            }`}
                          >
                            <Download size={13} /> Download for Windows (.exe)
                          </a>
                        )}
                        {macArm && (
                          <a
                            href={macArm}
                            target="_blank"
                            rel="noopener noreferrer"
                            className={`lola-onboarding__btn ${
                              userOS === 'mac' ? 'lola-onboarding__btn--primary' : 'lola-onboarding__btn--secondary'
                            }`}
                          >
                            <Download size={13} /> Download for Mac (Apple M1–M4)
                          </a>
                        )}
                        {macIntel && (
                          <a
                            href={macIntel}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="lola-onboarding__btn lola-onboarding__btn--ghost"
                          >
                            <Download size={13} /> Mac (Older Intel)
                          </a>
                        )}
                      </div>
                      <p className="lola-onboarding__downloads-tip">
                        First-open tip: On Windows, if a blue screen appears, click{' '}
                        <strong>More info → Run anyway</strong>. On Mac, right-click the app icon and click{' '}
                        <strong>Open</strong>.
                      </p>
                    </div>
                  )}
                </div>
              )}

              {!step.completed && step.id === 'briefing' && (
                <div className="lola-onboarding__actions">
                  {targetEmail ? (
                    <>
                      <label className="sr-only" htmlFor="onboarding-briefing-lang">
                        Briefing language
                      </label>
                      <select
                        id="onboarding-briefing-lang"
                        value={briefingLang}
                        onChange={(e) => setBriefingLang(e.target.value)}
                        className="lola-onboarding__select"
                      >
                        <option value="English">English</option>
                        <option value="Spanish">Español</option>
                      </select>
                      <button
                        type="button"
                        className="lola-onboarding__btn lola-onboarding__btn--primary"
                        onClick={handleOneClickBriefing}
                        disabled={savingBriefing}
                      >
                        {savingBriefing && <Loader2 size={14} className="animate-spin" />}
                        Turn On Daily Briefing to {targetEmail}
                      </button>
                    </>
                  ) : (
                    <Link
                      to="/settings?tab=briefing"
                      className="lola-onboarding__btn lola-onboarding__btn--primary"
                    >
                      Choose Briefing Email
                    </Link>
                  )}
                  <Link
                    to="/settings?tab=integrations"
                    className="lola-onboarding__btn lola-onboarding__btn--ghost"
                  >
                    Optional: Link Gmail or Outlook
                  </Link>
                </div>
              )}

              {!step.completed && step.id === 'compliance' && (
                <div className="lola-onboarding__actions">
                  <Link
                    to="/compliance"
                    className="lola-onboarding__btn lola-onboarding__btn--primary"
                  >
                    Open Easy Permit &amp; License Setup
                  </Link>
                </div>
              )}

              {!step.completed && step.id === 'team' && (
                <div className="lola-onboarding__actions">
                  <Link
                    to="/settings?tab=team"
                    className="lola-onboarding__btn lola-onboarding__btn--primary"
                  >
                    Invite Team Members
                  </Link>
                  <button
                    type="button"
                    className="lola-onboarding__btn lola-onboarding__btn--ghost"
                    onClick={handleMarkSolo}
                  >
                    I work solo for now
                  </button>
                </div>
              )}
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}
