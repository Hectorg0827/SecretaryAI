import React, { useEffect, useState } from 'react';
import { open } from '@tauri-apps/plugin-shell';
import { clearToken } from '../auth';
import { tr, useT } from '../i18n';
import { LanguageToggle } from '../i18n/LanguageToggle';
import QbDesktopHelper from '../components/QbDesktopHelper';
import { clearPendingLanguage, syncLanguageWithServer } from '../i18n/sync';
import {
  clearOfflineCopies, loadWithOffline, offlineBannerText, onReconnect,
  type Loaded, type OfflineKind,
} from '../offline';

const APP_URL =
  (typeof window !== 'undefined' && (window as any).__SECRETARY_APP_URL__) ||
  (import.meta.env.VITE_APP_URL as string | undefined) ||
  'https://lionbi.app';

type State = 'loading' | 'ready' | 'error';

/**
 * Native dashboard shell. Fetches the real dashboard summary from the backend
 * (authenticated via the OS-vault token) and renders it natively — no remote
 * iframe in the privileged webview. The full web UI is reachable via the
 * external browser (secure: not a Tauri webview).
 */
const SECTIONS: { kind: Exclude<OfflineKind, 'dashboard'>; title: string }[] = [
  { kind: 'briefing', title: 'Morning briefing' },
  { kind: 'accounts', title: 'Accounts' },
  { kind: 'inventory', title: 'Inventory' },
  { kind: 'recent_chat', title: 'Recent Lola chats' },
];

/** First array found in a payload (the endpoints wrap lists differently). */
function listOf(value: unknown): unknown[] | null {
  if (Array.isArray(value)) return value;
  if (value && typeof value === 'object') {
    for (const v of Object.values(value as Record<string, unknown>)) if (Array.isArray(v)) return v;
  }
  return null;
}

function labelOf(item: unknown): string {
  if (item && typeof item === 'object') {
    const o = item as Record<string, unknown>;
    for (const key of ['name', 'product_name', 'title', 'customer_name', 'headline']) {
      if (typeof o[key] === 'string' && o[key]) return o[key] as string;
    }
  }
  return typeof item === 'string' ? item : 'Item';
}

/**
 * Native dashboard shell. Fetches the real dashboard summary from the backend
 * (authenticated via the OS-vault token) and renders it natively — no remote
 * iframe in the privileged webview. Works offline from an encrypted local copy
 * (read-only). The full web UI is reachable via the external browser.
 */
export default function Dashboard({ onSignOut }: { onSignOut: () => void }) {
  const { t } = useT();
  const [state, setState] = useState<State>('loading');
  const [summary, setSummary] = useState<Record<string, any> | null>(null);
  const [offlineAsOf, setOfflineAsOf] = useState<string | null>(null);
  const [sections, setSections] = useState<Partial<Record<OfflineKind, Loaded | null>>>({});
  const [error, setError] = useState<string | null>(null);
  const [signOutError, setSignOutError] = useState<string | null>(null);
  const [langSaveFailed, setLangSaveFailed] = useState(false);

  async function load() {
    setState('loading');
    setError(null);
    const kinds: OfflineKind[] = ['dashboard', ...SECTIONS.map((x) => x.kind)];
    const results = await Promise.allSettled(kinds.map((kind) => loadWithOffline(kind)));
    const next: Partial<Record<OfflineKind, Loaded | null>> = {};
    let oldestOffline: string | null = null;
    results.forEach((result, index) => {
      const kind = kinds[index];
      next[kind] = result.status === 'fulfilled' ? result.value : null;
      if (result.status === 'fulfilled' && result.value.source === 'offline'
          && (!oldestOffline || result.value.asOf < oldestOffline)) {
        oldestOffline = result.value.asOf;
      }
    });
    setSections(next);
    setOfflineAsOf(oldestOffline);
    const dash = results[0];
    if (dash.status === 'fulfilled') {
      setSummary(dash.value.data as Record<string, any>);
      setState('ready');
    } else {
      setError(dash.reason instanceof Error ? dash.reason.message : tr('dash.unreachable'));
      setState('error');
    }
  }

  useEffect(() => {
    load();
    // Save a choice made on the login screen, or show the profile's language.
    void syncLanguageWithServer().then((saved) => { if (!saved) setLangSaveFailed(true); });
    return onReconnect(() => { load(); });
  }, []);

  async function signOut() {
    setSignOutError(null);
    try {
      await clearToken();
      await clearOfflineCopies();
      clearPendingLanguage();
      onSignOut();
    } catch (e) {
      setSignOutError(e instanceof Error ? e.message : tr('dash.signOutFailed'));
    }
  }

  // Render any scalar top-level metrics the summary exposes, defensively.
  const metrics = summary
    ? Object.entries(summary).filter(
        ([, v]) => typeof v === 'number' || typeof v === 'string',
      )
    : [];

  return (
    <div style={s.page}>
      <header style={s.header}>
        <span style={s.logo}>Lion BI</span>
        <div style={{ display: 'flex', gap: 10 }}>
          <LanguageToggle signedIn onSaveResult={(saved) => setLangSaveFailed(!saved)} />
          <button style={s.ghost} onClick={() => open(APP_URL)}>{t('dash.openApp')}</button>
          <button style={s.ghost} onClick={load}>{t('dash.refresh')}</button>
          <button style={s.ghost} onClick={signOut}>{t('dash.signOut')}</button>
        </div>
      </header>

      <main style={s.main}>
        {offlineAsOf && (
          <div role="status" aria-label="Offline" style={s.offlineBanner}>{offlineBannerText(offlineAsOf)}</div>
        )}
        {signOutError && <div style={s.errorBox} role="alert">{signOutError}</div>}
        {langSaveFailed && <div style={s.errorBox} role="alert">{t('dash.langSaveFailed')}</div>}
        {state === 'loading' && <div style={s.muted}>{t('dash.loading')}</div>}
        <QbDesktopHelper />

        {state === 'error' && (
          <div style={s.errorBox}>
            <div style={{ fontWeight: 600, marginBottom: 6 }}>{t('dash.cantLoad')}</div>
            <div style={{ fontSize: 13, color: '#b42318' }}>{error}</div>
            <button style={{ ...s.ghost, marginTop: 12 }} onClick={load}>{t('dash.retry')}</button>
          </div>
        )}

        {state === 'ready' && (
          <>
            {metrics.length > 0 ? (
              <div style={s.grid}>
                {metrics.map(([k, v]) => (
                  <div key={k} style={s.tile}>
                    <div style={s.tileValue}>{String(v)}</div>
                    <div style={s.tileLabel}>{k.replace(/_/g, ' ')}</div>
                  </div>
                ))}
              </div>
            ) : (
              <div style={s.muted}>
                {t('dash.noMetrics')}
              </div>
            )}
            <div style={{ ...s.grid, marginTop: 20 }}>
              {SECTIONS.map(({ kind, title }) => {
                const loaded = sections[kind];
                const items = loaded ? listOf(loaded.data) : null;
                return (
                  <section key={kind} aria-label={title} style={s.tile}>
                    <div style={{ fontWeight: 600, marginBottom: 6 }}>{title}</div>
                    {!loaded ? (
                      <div style={s.muted}>Not available right now.</div>
                    ) : items ? (
                      <ul style={{ margin: 0, paddingLeft: 16, fontSize: 13 }}>
                        {items.slice(0, 3).map((item, i) => <li key={i}>{labelOf(item)}</li>)}
                        {items.length === 0 && <li style={{ listStyle: 'none' }}>Nothing to show.</li>}
                      </ul>
                    ) : (
                      <div style={s.muted}>Loaded.</div>
                    )}
                  </section>
                );
              })}
            </div>
          </>
        )}
      </main>
    </div>
  );
}

const s: Record<string, React.CSSProperties> = {
  page: { minHeight: '100vh', background: '#f7f8fa', color: '#101828', fontFamily: "'Inter', system-ui, sans-serif" },
  header: {
    display: 'flex', alignItems: 'center', justifyContent: 'space-between',
    padding: '14px 20px', borderBottom: '1px solid #e4e7ec', background: '#fff',
  },
  logo: { fontWeight: 700, letterSpacing: '0.08em', textTransform: 'uppercase', color: '#2457e6' },
  ghost: {
    background: 'transparent', border: '1px solid #d0d5dd', color: '#475467',
    padding: '7px 12px', borderRadius: 8, fontSize: 13, cursor: 'pointer',
  },
  main: { padding: 24 },
  muted: { color: '#475467', fontSize: 14 },
  grid: { display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(160px, 1fr))', gap: 14 },
  tile: { background: '#fff', border: '1px solid #d0d5dd', borderRadius: 12, padding: 16 },
  tileValue: { fontSize: 24, fontWeight: 700, color: '#101828' },
  tileLabel: { fontSize: 12, color: '#475467', marginTop: 4, textTransform: 'capitalize' },
  offlineBanner: {
    background: '#fffaeb', border: '1px solid #fedf89', color: '#93370d', borderRadius: 10,
    padding: '10px 14px', fontSize: 13, marginBottom: 16,
  },
  errorBox: { background: '#fef3f2', border: '1px solid #fecdca', borderRadius: 12, padding: 20, maxWidth: 460 },
};
