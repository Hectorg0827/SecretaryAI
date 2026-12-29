import { useEffect, useRef } from 'react';
import { api } from '../../lib/api';

export type ReportAccess = { dataset: string; revision: string; ttl_ms: number };
export type DisplayAccess = ReportAccess & { deadline: number };

// Subtract the entire round trip, so slow responses never extend the server's limit.
export function checkedAccess(access: ReportAccess, dataset: string, sent: number): DisplayAccess {
  const now = Date.now();
  if (!access || access.dataset !== dataset || !/^[a-f0-9]{64}$/.test(access.revision)
    || !Number.isInteger(access.ttl_ms) || access.ttl_ms <= 0 || access.ttl_ms > 40000
    || now < sent || now >= sent + access.ttl_ms || document.visibilityState === 'hidden') {
    throw new Error('Report access could not be verified');
  }
  return { ...access, deadline: sent + access.ttl_ms };
}

// Only active, visible results renew. The deadline stays armed while a request
// is pending. Neither the revision nor any reporting data is saved to storage.
export function useReportAccess(access: DisplayAccess | undefined, onLoss: () => void) {
  const loss = useRef(onLoss);
  loss.current = onLoss;
  useEffect(() => {
    if (!access) return;
    const token = localStorage.getItem('secretary_token');
    let stopped = false;
    let refresh: number | undefined;
    let expiry: number | undefined;
    const stop = () => {
      stopped = true;
      window.clearTimeout(refresh);
      window.clearTimeout(expiry);
    };
    const invalidate = () => {
      if (stopped) return;
      stop();
      loss.current();
    };
    const schedule = (deadline: number) => {
      const remaining = deadline - Date.now();
      if (remaining <= 0 || remaining > 40000) return invalidate();
      window.clearTimeout(expiry);
      expiry = window.setTimeout(invalidate, remaining);
      if (remaining <= 30000) return;
      refresh = window.setTimeout(async () => {
        const sent = Date.now();
        if (sent >= deadline || document.visibilityState === 'hidden'
          || token !== localStorage.getItem('secretary_token')) return invalidate();
        try {
          const reply = await api.post<ReportAccess>('/api/report-studio/access-status', { dataset: access.dataset });
          if (stopped) return;
          const next = checkedAccess(reply, access.dataset, sent);
          if (Date.now() >= deadline || next.revision !== access.revision
            || token !== localStorage.getItem('secretary_token')) return invalidate();
          schedule(next.deadline);
        } catch { invalidate(); }
      }, Math.min(30000, remaining - 5000));
    };
    schedule(access.deadline);
    window.addEventListener('pagehide', invalidate);
    return () => {
      stop();
      window.removeEventListener('pagehide', invalidate);
    };
  }, [access]);
}
