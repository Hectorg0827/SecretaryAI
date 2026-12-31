import { api } from './api';

/** Company-wide automation kill switch state (GET /api/safety/automation). */
export interface AutomationState {
  paused: boolean;
  source: 'company' | 'platform' | 'unavailable' | 'default';
  reason: string | null;
  changed_by: string | null;
  changed_at: string | null;
  allow_manager_toggle: boolean;
  platform_emergency_stop: boolean;
  can_toggle: boolean;
  can_change_manager_access: boolean;
}

export const safetyApi = {
  state: () => api.get<AutomationState>('/api/safety/automation'),
  pause: (reason?: string) => api.post<AutomationState>('/api/safety/automation/pause', { reason: reason || null }),
  resume: () => api.post<AutomationState>('/api/safety/automation/resume', {}),
  setManagerAccess: (allowed: boolean) =>
    api.put<AutomationState>('/api/safety/automation/manager-access', { allowed }),
};

/** Small event bus so the header indicator refreshes right after a tap. */
export const AUTOMATION_CHANGED_EVENT = 'lionbi:automation-changed';
export function announceAutomationChange(state: AutomationState): void {
  window.dispatchEvent(new CustomEvent<AutomationState>(AUTOMATION_CHANGED_EVENT, { detail: state }));
}
