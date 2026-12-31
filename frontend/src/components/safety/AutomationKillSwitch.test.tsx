import { afterEach, describe, expect, it } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { AutomationKillSwitch } from './AutomationKillSwitch';
import { AutomationPausedIndicator } from './AutomationPausedIndicator';
import { AUTOMATION_CHANGED_EVENT, type AutomationState } from '../../lib/safety';
import { button, cleanup, click, flush, mockApi, render, setRole } from '../logistics/logisticsTestHarness';
import { act } from 'react';

const STATE = '/api/safety/automation';
const running: AutomationState = {
  paused: false, source: 'default', reason: null, changed_by: null, changed_at: null,
  allow_manager_toggle: false, platform_emergency_stop: false, can_toggle: true,
  can_change_manager_access: true,
};
const paused: AutomationState = { ...running, paused: true, source: 'company', reason: 'Checking orders' };

afterEach(cleanup);

describe('Stop all automation button', () => {
  it('pauses with one tap and the header indicator appears', async () => {
    setRole('owner');
    const api = mockApi({ [STATE]: running }, { [`${STATE}/pause`]: paused });
    const container = await render(
      <MemoryRouter><AutomationPausedIndicator /><AutomationKillSwitch /></MemoryRouter>,
    );
    await flush();
    expect(container.querySelector('[data-testid="automation-paused-indicator"]')).toBeNull();
    await click(button(container, 'Stop all automation'));
    expect(api.post).toHaveBeenCalledWith(`${STATE}/pause`, { reason: null });
    expect(container.querySelector('[data-testid="automation-status"]')?.textContent).toContain('Checking orders');
    expect(container.querySelector('[data-testid="automation-paused-indicator"]')?.textContent)
      .toContain('Automation is stopped');
  });

  it('resumes from the paused state', async () => {
    setRole('owner');
    const api = mockApi({ [STATE]: paused }, { [`${STATE}/resume`]: running });
    const container = await render(<MemoryRouter><AutomationKillSwitch /></MemoryRouter>);
    await flush();
    await click(button(container, 'Turn automation back on'));
    expect(api.post).toHaveBeenCalledWith(`${STATE}/resume`, {});
    expect(button(container, 'Stop all automation')).toBeDefined();
  });

  it('disables the button for a manager the owner has not allowed', async () => {
    setRole('manager');
    mockApi({ [STATE]: { ...running, can_toggle: false, can_change_manager_access: false } });
    const container = await render(<MemoryRouter><AutomationKillSwitch /></MemoryRouter>);
    await flush();
    expect(button(container, 'Stop all automation')?.disabled).toBe(true);
    expect(container.textContent).not.toContain('Let managers stop');
  });

  it('indicator explains a platform emergency stop and offers no restart', async () => {
    mockApi({ [STATE]: { ...paused, source: 'platform', platform_emergency_stop: true } });
    const container = await render(<MemoryRouter><AutomationPausedIndicator /></MemoryRouter>);
    await flush();
    const bar = container.querySelector('[data-testid="automation-paused-indicator"]');
    expect(bar?.textContent).toContain('maintenance');
    expect(bar?.querySelector('a')).toBeNull();
    await act(async () => {
      window.dispatchEvent(new CustomEvent(AUTOMATION_CHANGED_EVENT, { detail: running }));
    });
    expect(container.querySelector('[data-testid="automation-paused-indicator"]')).toBeNull();
  });
});
