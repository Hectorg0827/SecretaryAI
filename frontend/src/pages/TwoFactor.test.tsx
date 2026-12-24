import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { expect, it, vi } from 'vitest';
import { api } from '../lib/api';
import { TwoFASection } from './Settings';

const button = (node: HTMLElement, label: string) => Array.from(node.querySelectorAll('button')).find((b) => b.textContent?.trim() === label);

it('sends the sign-in code under the name the server reads', async () => {
  vi.spyOn(api, 'get').mockResolvedValue({ totp_enabled: false });
  const post = vi.spyOn(api, 'post').mockResolvedValue({ secret: 'KEY', otpauth_url: '' });
  const node = document.createElement('div');
  const root = createRoot(node);
  await act(async () => root.render(<TwoFASection />));
  await act(async () => { button(node, 'Enable')?.click(); });
  const input = node.querySelector('input')!;
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, '123456');
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
  await act(async () => { button(node, 'Verify & activate')?.click(); });
  expect(post).toHaveBeenLastCalledWith('/auth/2fa/verify', { code: '123456' });
  await act(async () => root.unmount());
});
