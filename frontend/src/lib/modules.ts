import { useEffect, useState } from 'react';
import { api } from './api';

/**
 * Optional modules the server can switch off (docs/ACTION_PLAN_TO_LAUNCH.md
 * step 1.6). The UI only uses this to hide menu entries and routes; the server
 * refuses requests to a switched-off module whatever the UI shows.
 */
export type ServerModule = 'logistics' | 'compliance' | 'computer_use';
export type ServerModules = Record<ServerModule, boolean> & { watches?: boolean };

/** Fail closed: until the server confirms a module is on, treat it as off. */
export const MODULES_OFF: ServerModules = Object.freeze({
  logistics: false,
  compliance: false,
  computer_use: false,
});

let pending: Promise<ServerModules> | null = null;

function normalize(raw: unknown): ServerModules {
  const value = (raw ?? {}) as Partial<Record<ServerModule | "watches", unknown>>;
  // Only an explicit boolean true turns a module on.
  return {
    logistics: value.logistics === true,
    compliance: value.compliance === true,
    computer_use: value.computer_use === true,
    ...(value.watches === true ? { watches: true } : {}),
  };
}

/** Read the server's module switches once per page load; retry after a failure. */
export function loadServerModules(): Promise<ServerModules> {
  if (!pending) {
    pending = api
      .get<unknown>('/api/settings/modules')
      .then(normalize)
      .catch(() => {
        pending = null;
        return MODULES_OFF;
      });
  }
  return pending;
}

/** Test helper: forget the cached answer. */
export function resetServerModulesCache(): void {
  pending = null;
}

export function useServerModules(): { modules: ServerModules; loaded: boolean } {
  const [state, setState] = useState<{ modules: ServerModules; loaded: boolean }>({
    modules: MODULES_OFF,
    loaded: false,
  });
  useEffect(() => {
    let active = true;
    loadServerModules().then((modules) => {
      if (active) setState({ modules, loaded: true });
    });
    return () => {
      active = false;
    };
  }, []);
  return state;
}
