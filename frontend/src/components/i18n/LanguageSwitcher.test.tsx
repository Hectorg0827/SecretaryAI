import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({ updateMyLanguage: vi.fn(), getMyLanguage: vi.fn() }));
vi.mock('../../lib/api', () => ({
  api: { settings: mocks, auth: { login: vi.fn(), verify2fa: vi.fn() } },
}));

import { Login } from '../../pages/Login';
import { useLanguageStore } from '../../lib/i18n';

let root: Root | undefined;
let host: HTMLDivElement | undefined;

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  localStorage.clear();
  useLanguageStore.setState({ lang: 'en' });
  vi.clearAllMocks();
});

afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  host?.remove();
  root = undefined;
  host = undefined;
});

describe('login language switcher', () => {
  it('shows English by default and switches the page to Spanish without a server call', async () => {
    host = document.createElement('div');
    document.body.appendChild(host);
    root = createRoot(host);
    await act(async () => root!.render(<MemoryRouter><Login /></MemoryRouter>));
    expect(host.textContent).toContain('Welcome back');

    const spanish = [...host.querySelectorAll('button')].find((b) => b.textContent === 'Español');
    expect(spanish).toBeDefined();
    await act(async () => spanish!.click());

    expect(host.textContent).toContain('Bienvenido de nuevo');
    expect(host.textContent).toContain('Iniciar sesión en Lion BI');
    expect(localStorage.getItem('lionbi_language')).toBe('es');
    expect(document.documentElement.lang).toBe('es');
    // Not signed in yet: nothing is sent to the profile from the login page.
    expect(mocks.updateMyLanguage).not.toHaveBeenCalled();
  });
});
