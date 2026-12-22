import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn(), put: vi.fn() }));
vi.mock('../lib/api', () => ({ api: { get: mocks.get, post: mocks.post, put: mocks.put } }));

import { AlertChannelsSection } from './AlertChannelsSection';

const baseState = () => ({
  preferences: { language: 'en', urgent_channels: ['push'], routine_channels: ['push'] },
  channels: [
    { channel: 'push', available: true, provider: 'push', needs_consent: false, consent: null },
    { channel: 'email', available: false, provider: 'email', needs_consent: false, consent: null },
    { channel: 'sms', available: true, provider: 'twilio', needs_consent: true, consent: null },
    { channel: 'whatsapp', available: false, provider: 'twilio', needs_consent: true, consent: null },
    { channel: 'telegram', available: true, provider: 'telegram', needs_consent: true,
      consent: { status: 'active', address: '•••242', consented_at: 'x', verified_at: 'x', revoked_at: null, revoked_via: null } },
  ],
  recent_deliveries: [{ id: 'd1', channel: 'push', alert_type: 'low_stock', severity: 'urgent', status: 'sent', attempts: 2, created_at: 'x' }],
});

let root: Root | undefined;
let container: HTMLDivElement | undefined;

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  vi.clearAllMocks();
  mocks.get.mockResolvedValue(baseState());
  mocks.post.mockResolvedValue({ status: 'code_sent' });
  mocks.put.mockResolvedValue({});
});

afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  root = undefined;
  container?.remove();
  container = undefined;
});

async function render() {
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => root?.render(<AlertChannelsSection />));
  return container;
}

const setInput = (el: HTMLInputElement, value: string) => {
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(el, value);
  el.dispatchEvent(new Event('input', { bubbles: true }));
};

describe('alert channel settings', () => {
  it('shows consent state and blocks channels that are off or unverified', async () => {
    const node = await render();
    expect(node.textContent).toContain('Not switched on');
    expect(node.textContent).toContain('Not set up');
    expect(node.textContent).toContain('On — you agreed and verified (•••242)');
    expect(node.textContent).toContain('after 2 tries');
    const sms = node.querySelector<HTMLInputElement>('input[aria-label="Text message (SMS) for urgent alerts"]')!;
    const telegram = node.querySelector<HTMLInputElement>('input[aria-label="Telegram for urgent alerts"]')!;
    expect(sms.disabled).toBe(true);
    expect(telegram.disabled).toBe(false);
  });

  it('requires explicit consent before sending a phone code, then verifies', async () => {
    const node = await render();
    const send = [...node.querySelectorAll('button')].find((b) => b.textContent === 'Send code')!;
    await act(async () => setInput(node.querySelector<HTMLInputElement>('#alert-phone')!, '+13055550123'));
    expect(send.disabled).toBe(true);
    await act(async () => node.querySelector<HTMLInputElement>('#alert-consent')!.click());
    expect(send.disabled).toBe(false);
    await act(async () => send.click());
    expect(mocks.post).toHaveBeenCalledWith('/api/alert-channels/phone/start',
      { channel: 'sms', phone: '+13055550123', consent: true });
    await act(async () => setInput(node.querySelector<HTMLInputElement>('input[aria-label="Verification code"]')!, '123456'));
    const verify = [...node.querySelectorAll('button')].find((b) => b.textContent === 'Verify')!;
    await act(async () => verify.click());
    expect(mocks.post).toHaveBeenCalledWith('/api/alert-channels/phone/verify', { channel: 'sms', code: '123456' });
  });

  it('saves preferences and can turn a channel off', async () => {
    const node = await render();
    await act(async () => node.querySelector<HTMLInputElement>('input[aria-label="Telegram for urgent alerts"]')!.click());
    const save = [...node.querySelectorAll('button')].find((b) => b.textContent === 'Save alert choices')!;
    await act(async () => save.click());
    expect(mocks.put).toHaveBeenCalledWith('/api/alert-channels/preferences',
      { language: 'en', urgent_channels: ['push', 'telegram'], routine_channels: ['push'] });
    const off = [...node.querySelectorAll('button')].find((b) => b.textContent === 'Turn off')!;
    await act(async () => off.click());
    expect(mocks.post).toHaveBeenCalledWith('/api/alert-channels/telegram/revoke', {});
  });

  it('sends WhatsApp when it is the only phone channel switched on', async () => {
    const state = baseState();
    state.channels[2].available = false;  // sms off
    state.channels[3].available = true;   // whatsapp on
    mocks.get.mockResolvedValue(state);
    const node = await render();
    expect(node.querySelector<HTMLSelectElement>('select[aria-label="Phone channel"]')!.value).toBe('whatsapp');
    await act(async () => setInput(node.querySelector<HTMLInputElement>('#alert-phone')!, '+13055550123'));
    await act(async () => node.querySelector<HTMLInputElement>('#alert-consent')!.click());
    const send = [...node.querySelectorAll('button')].find((b) => b.textContent === 'Send code')!;
    await act(async () => send.click());
    expect(mocks.post).toHaveBeenCalledWith('/api/alert-channels/phone/start',
      { channel: 'whatsapp', phone: '+13055550123', consent: true });
  });
});
