import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({ get: vi.fn(), put: vi.fn() }));
vi.mock('../lib/api', () => ({ api: { get: mocks.get, put: mocks.put } }));

import { useLanguageStore } from '../lib/i18n';
import { IndustryPackageSection, INDUSTRY_PACKAGE_PATH } from './IndustryPackageSection';

const serverState = (overrides = {}) => ({
  industry_module: 'wholesale_distribution',
  stored_value_valid: true,
  available: [
    { slug: 'wholesale_distribution', name: 'Wholesale Distribution', description: 'Server text W', business_model: 'B2B' },
    { slug: 'food_import', name: 'Specialty Food Import', description: 'Server text F', business_model: 'B2B' },
    { slug: 'auto_parts', name: 'Auto Parts', description: 'Parts for repair shops.', business_model: 'B2B' },
  ],
  ...overrides,
});

let root: Root | undefined;
let container: HTMLDivElement | undefined;

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  vi.clearAllMocks();
  useLanguageStore.getState().setLang('en');
  mocks.get.mockResolvedValue(serverState());
  mocks.put.mockResolvedValue({ industry_module: 'food_import' });
});

afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  root = undefined;
  container?.remove();
  container = undefined;
  useLanguageStore.getState().setLang('en');
});

async function render() {
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => root?.render(<IndustryPackageSection />));
  return container;
}

const radios = (node: HTMLElement) => [...node.querySelectorAll<HTMLInputElement>('input[type="radio"]')];
const saveButton = (node: HTMLElement) => [...node.querySelectorAll('button')].find((b) => b.textContent === 'Save')!;

describe('industry package picker', () => {
  it('lists every package the server offers, in plain language, with the current one chosen', async () => {
    const node = await render();
    expect(mocks.get).toHaveBeenCalledWith(INDUSTRY_PACKAGE_PATH);
    expect(radios(node).map((r) => r.value)).toEqual(['wholesale_distribution', 'food_import', 'auto_parts']);
    expect(node.textContent).toContain('Wholesale distribution');
    expect(node.textContent).toContain('Specialty food import');
    expect(node.textContent).toContain('You import packaged or chilled foods');
    // A package the web app has no wording for yet still shows, with server text.
    expect(node.textContent).toContain('Auto Parts');
    expect(node.textContent).toContain('Parts for repair shops.');
    expect(radios(node)[0].checked).toBe(true);
    expect(saveButton(node).disabled).toBe(true);
  });

  it('saves only the chosen package, never a company id', async () => {
    const node = await render();
    await act(async () => radios(node)[1].click());
    expect(saveButton(node).disabled).toBe(false);
    await act(async () => saveButton(node).click());
    expect(mocks.put).toHaveBeenCalledTimes(1);
    expect(mocks.put).toHaveBeenCalledWith(INDUSTRY_PACKAGE_PATH, { industry_module: 'food_import' });
    expect(node.textContent).toContain('Industry package saved');
    expect(saveButton(node).disabled).toBe(true);
  });

  it('shows a plain error when saving fails', async () => {
    mocks.put.mockRejectedValue(new Error('403 Only the account owner can change the industry package'));
    const node = await render();
    await act(async () => radios(node)[1].click());
    await act(async () => saveButton(node).click());
    expect(node.querySelector('[role="alert"]')?.textContent).toBe(
      'Could not save the industry package. Please try again.');
  });

  it('lets the owner re-save when the stored package is no longer offered', async () => {
    mocks.get.mockResolvedValue(serverState({ stored_value_valid: false }));
    const node = await render();
    expect(node.textContent).toContain('no longer offered');
    expect(saveButton(node).disabled).toBe(false);
  });

  it('shows an error when the packages cannot be loaded', async () => {
    mocks.get.mockRejectedValue(new Error('network'));
    const node = await render();
    expect(node.querySelector('[role="alert"]')?.textContent).toContain('Could not load the industry packages');
  });

  it('speaks Spanish', async () => {
    useLanguageStore.getState().setLang('es');
    const node = await render();
    expect(node.textContent).toContain('Importación de alimentos especiales');
    expect(node.textContent).toContain('Guardar');
  });
});
