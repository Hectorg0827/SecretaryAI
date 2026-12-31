import React, { useEffect, useState } from 'react';
import { Wifi, WifiOff, Monitor, Apple, RefreshCw } from 'lucide-react';
import { api, AgentStatus } from '../../lib/api';
import { useT, type TranslationKey } from '../../lib/i18n';

function greetingKey(): TranslationKey {
  const h = new Date().getHours();
  if (h < 12) return 'topbar.goodMorning';
  if (h < 17) return 'topbar.goodAfternoon';
  return 'topbar.goodEvening';
}

function PlatformIcon({ platform }: { platform: string | null }) {
  if (platform === 'windows') return <Monitor size={11} className="opacity-70" />;
  if (platform === 'macos')   return <Apple    size={11} className="opacity-70" />;
  return null;
}

export function TopBar() {
  const { t, formatDate } = useT();
  const [agent, setAgent]     = useState<AgentStatus | null>(null);
  const [rotating, setRotating] = useState(false);

  const fetchStatus = async () => {
    try {
      const s = await api.agent.status();
      setAgent(s);
    } catch { /* no agent configured yet */ }
  };

  useEffect(() => {
    fetchStatus();
    const interval = setInterval(fetchStatus, 60_000);
    return () => clearInterval(interval);
  }, []);

  const refresh = () => {
    setRotating(true);
    fetchStatus().finally(() => setTimeout(() => setRotating(false), 600));
  };

  return (
    <div className="h-14 flex-shrink-0 border-b border-slate-200 bg-white px-6 flex items-center justify-between">
      {/* Greeting */}
      <div>
        <span className="text-sm font-semibold text-slate-800">{t(greetingKey())}</span>
        <span className="ml-2 text-sm text-slate-400">{formatDate(new Date(), { weekday: 'long', month: 'long', day: 'numeric' })}</span>
      </div>

      {/* Desktop sync status pill */}
      <div className="flex items-center gap-3">
        <button
          onClick={refresh}
          type="button"
          className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-md text-slate-400 hover:text-slate-600 transition-colors"
          title={t('topbar.refreshStatus')}
          aria-label={t('topbar.refreshStatus')}
        >
          <RefreshCw size={13} className={rotating ? 'animate-spin' : ''} />
        </button>

        {agent === null || (!agent.connected && !agent.last_seen) ? (
          <span className="text-xs text-slate-400">{t('topbar.syncNotConfigured')}</span>
        ) : agent.connected ? (
          <div className="flex items-center gap-1.5 px-3 py-1 rounded-full bg-emerald-50 border border-emerald-200 text-emerald-700 text-xs font-medium">
            <span className="w-1.5 h-1.5 rounded-full bg-emerald-500 animate-pulse" />
            <PlatformIcon platform={agent.platform} />
            <span>{t('topbar.syncConnected')}</span>
            {agent.agent_version && (
              <span className="opacity-60 ml-0.5">v{agent.agent_version}</span>
            )}
          </div>
        ) : (
          <div className="flex items-center gap-1.5 px-3 py-1 rounded-full bg-slate-100 border border-slate-200 text-slate-500 text-xs font-medium">
            <WifiOff size={11} />
            <span>{t('topbar.syncOffline')}</span>
          </div>
        )}
      </div>
    </div>
  );
}
