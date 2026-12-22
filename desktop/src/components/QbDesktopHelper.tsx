/**
 * "Connect QuickBooks Desktop" button for the dashboard.
 *
 * 1. Asks the backend to start QuickBooks Desktop setup.
 * 2. Opens the provider's authorization page (download the .QWC file and
 *    allow access in QuickBooks Web Connector) in the system browser, after
 *    checking it is a plain https:// link.
 * 3. Starts the bundled QuickBooks helper through the narrow Rust command
 *    `launch_qb_helper`. On a computer where the helper has never registered,
 *    Rust first gets a one-time registration code from the server with the
 *    signed-in session and gives it only to the helper; the webview never
 *    sees it. The command takes only the company id and the setup id, both
 *    checked again in Rust; the server address comes from the build.
 * 4. Checks the setup status every few seconds and says, in plain words,
 *    whether QuickBooks is connected.
 *
 * QuickBooks Desktop runs only on Windows, so other computers get a short
 * explanation instead of the button.
 */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { open } from '@tauri-apps/plugin-shell';
import { authFetch, loadToken } from '../auth';
import { tr, useT, type TranslationKey } from '../i18n';

export type HelperState =
  | 'idle' | 'starting' | 'waiting' | 'connected' | 'not_installed' | 'unsupported' | 'error';

type LaunchOutcome = 'started' | 'already_running' | 'not_installed' | 'unsupported_os';

export const POLL_MS = 5000;
/** Stop checking after this many tries (about 10 minutes at 5 s). */
export const MAX_POLLS = 120;

const UUID = /^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/;
const END_USER_ID = /^[A-Za-z0-9_-]{1,128}$/;

/**
 * The provider authorization link, if it is safe to open: https only, no user
 * name or password in it. Anything else (http:, javascript:, data:, garbage)
 * gives null. Shared with the step-by-step wizard in pages/Setup.tsx.
 */
export function safeAuthFlowUrl(raw: unknown): string | null {
  if (typeof raw !== 'string' || !raw) return null;
  try {
    const url = new URL(raw);
    if (url.protocol !== 'https:' || url.username || url.password || !url.hostname) return null;
    return url.toString();
  } catch {
    return null;
  }
}

export function isWindows(): boolean {
  if (typeof navigator === 'undefined') return false;
  return /windows/i.test(`${navigator.userAgent} ${navigator.platform ?? ''}`);
}

/** Company id from the signed-in session token, if it is a well-formed UUID. */
export function companyIdFromToken(token: string | null): string | null {
  if (!token) return null;
  try {
    const part = token.split('.')[1] ?? '';
    const json = JSON.parse(atob(part.replace(/-/g, '+').replace(/_/g, '/')));
    const id = String(json?.company_id ?? '');
    return UUID.test(id) ? id : null;
  } catch {
    return null;
  }
}

const LABEL: Record<HelperState, TranslationKey> = {
  idle: 'qbHelper.idle',
  starting: 'qbHelper.starting',
  waiting: 'qbHelper.waiting',
  connected: 'qbHelper.connected',
  not_installed: 'qbHelper.notInstalled',
  unsupported: 'qbHelper.windowsOnly',
  error: 'qbHelper.error',
};

export default function QbDesktopHelper({ onConnected }: { onConnected?: () => void } = {}) {
  const { t } = useT();
  const windows = isWindows();
  const [state, setState] = useState<HelperState>(windows ? 'idle' : 'unsupported');
  const [detail, setDetail] = useState<string | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const alive = useRef(true);

  const stopPolling = () => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
  };

  /** One status check. Returns true when polling should continue. */
  const checkStatus = useCallback(async (): Promise<boolean> => {
    const res = await authFetch('/api/setup/qb-desktop/status');
    if (!res.ok) throw new Error(`status ${res.status}`);
    const data = await res.json();
    if (!alive.current) return false;
    if (data?.connected === true) {
      setState('connected');
      setDetail(null);
      onConnected?.();
      return false;
    }
    if (data?.status === 'error') {
      setState('error');
      setDetail(typeof data?.message === 'string' ? data.message : null);
      return false;
    }
    // Keep the "how to get the helper" help on screen while we wait: the
    // Web Connector authorization can still complete without it.
    setState((cur) => (cur === 'not_installed' ? cur : 'waiting'));
    return true;
  }, [onConnected]);

  const poll = useCallback((attempt: number) => {
    stopPolling();
    timer.current = setTimeout(async () => {
      if (!alive.current) return;
      try {
        const again = await checkStatus();
        if (!again) return;
      } catch {
        // A single failed check is not fatal; keep trying until the cap.
      }
      if (attempt + 1 >= MAX_POLLS) {
        setState((cur) => (cur === 'not_installed' ? cur : 'error'));
        setDetail(null);
        return;
      }
      poll(attempt + 1);
    }, POLL_MS);
  }, [checkStatus]);

  // Show "Connected" straight away if it already is. Failures stay quiet.
  useEffect(() => {
    alive.current = true;
    if (windows) {
      authFetch('/api/setup/qb-desktop/status')
        .then((res) => (res.ok ? res.json() : null))
        .then((data) => {
          if (alive.current && data?.connected === true) {
            setState((cur) => (cur === 'idle' ? 'connected' : cur));
            onConnected?.();
          }
        })
        .catch(() => undefined);
    }
    return () => { alive.current = false; stopPolling(); };
  }, [windows]);

  async function connect() {
    stopPolling();
    setDetail(null);
    if (!windows) { setState('unsupported'); return; }
    setState('starting');
    try {
      const companyId = companyIdFromToken(await loadToken());
      if (!companyId) throw new Error('no company');
      const res = await authFetch('/api/setup/qb-desktop/start', { method: 'POST' });
      if (!res.ok) throw new Error(`start ${res.status}`);
      const data = await res.json();
      const endUserId = typeof data?.end_user_id === 'string' ? data.end_user_id : '';
      if (!END_USER_ID.test(endUserId)) throw new Error('bad setup id');
      const authUrl = safeAuthFlowUrl(data?.auth_flow_url);
      if (!authUrl) {
        // Without the authorization page QuickBooks can never be linked, so
        // say so now instead of waiting for a connection that cannot come.
        setDetail(tr('setup.errUnsafe'));
        setState('error');
        return;
      }
      try {
        // System browser, never inside the privileged Tauri webview.
        await open(authUrl);
      } catch {
        setDetail(tr('setup.errOpen'));
        setState('error');
        return;
      }

      const outcome = await invoke<LaunchOutcome>('launch_qb_helper', { companyId, endUserId });
      if (!alive.current) return;
      if (outcome === 'unsupported_os') { setState('unsupported'); return; }
      if (outcome === 'not_installed') setState('not_installed');
      else if (outcome === 'started' || outcome === 'already_running') setState('waiting');
      else throw new Error('unknown outcome');
      poll(0);
    } catch (e) {
      if (!alive.current) return;
      // The native side rejects with a plain-words sentence (for example "Only
      // an owner or manager can connect QuickBooks Desktop"). It never
      // contains the registration code, which stays in Rust.
      if (typeof e === 'string' && e.length <= 300) setDetail(e);
      setState('error');
    }
  }

  const canClick = state === 'idle' || state === 'not_installed' || state === 'error';
  return (
    <section aria-label={t('qbHelper.title')} style={s.box}>
      <div style={{ fontWeight: 600, marginBottom: 6 }}>{t('qbHelper.title')}</div>
      <div role="status" data-state={state} style={s.status}>{t(LABEL[state])}</div>
      {state === 'not_installed' && <div style={s.help}>{t('qbHelper.howToGet')}</div>}
      {state === 'error' && detail && <div style={s.help}>{detail}</div>}
      {canClick && (
        <button type="button" style={s.button} onClick={connect}>
          {state === 'idle' ? t('qbHelper.button') : t('qbHelper.retry')}
        </button>
      )}
    </section>
  );
}

const s: Record<string, React.CSSProperties> = {
  box: { background: '#1e293b', border: '1px solid #334155', borderRadius: 12, padding: 16, marginBottom: 20, maxWidth: 460 },
  status: { fontSize: 14, color: '#cbd5e1', marginBottom: 10 },
  help: { fontSize: 13, color: '#94a3b8', marginBottom: 10 },
  button: {
    background: '#6366f1', border: 'none', color: '#fff', padding: '8px 14px',
    borderRadius: 8, fontSize: 13, cursor: 'pointer',
  },
};
