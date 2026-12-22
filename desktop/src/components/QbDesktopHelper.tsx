/**
 * "Connect QuickBooks Desktop" button for the dashboard.
 *
 * 1. Asks the backend to start QuickBooks Desktop setup.
 * 2. Starts the bundled QuickBooks helper through the narrow Rust command
 *    `launch_qb_helper` (it takes only the company id and the setup id, both
 *    checked again in Rust; the server address comes from the build).
 * 3. Checks the setup status every few seconds and says, in plain words,
 *    whether QuickBooks is connected.
 *
 * QuickBooks Desktop runs only on Windows, so other computers get a short
 * explanation instead of the button.
 */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { invoke } from '@tauri-apps/api/core';
import { authFetch, loadToken } from '../auth';
import { useT, type TranslationKey } from '../i18n';

export type HelperState =
  | 'idle' | 'starting' | 'waiting' | 'connected' | 'not_installed' | 'unsupported' | 'error';

type LaunchOutcome = 'started' | 'already_running' | 'not_installed' | 'unsupported_os';

export const POLL_MS = 5000;
/** Stop checking after this many tries (about 10 minutes at 5 s). */
export const MAX_POLLS = 120;

const UUID = /^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$/;
const END_USER_ID = /^[A-Za-z0-9_-]{1,128}$/;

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

export default function QbDesktopHelper() {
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
      return false;
    }
    if (data?.status === 'error') {
      setState('error');
      setDetail(typeof data?.message === 'string' ? data.message : null);
      return false;
    }
    setState('waiting');
    return true;
  }, []);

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
        setState('error');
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

      const outcome = await invoke<LaunchOutcome>('launch_qb_helper', { companyId, endUserId });
      if (!alive.current) return;
      if (outcome === 'not_installed') { setState('not_installed'); return; }
      if (outcome === 'unsupported_os') { setState('unsupported'); return; }
      if (outcome !== 'started' && outcome !== 'already_running') throw new Error('unknown outcome');
      setState('waiting');
      poll(0);
    } catch {
      if (alive.current) setState('error');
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
