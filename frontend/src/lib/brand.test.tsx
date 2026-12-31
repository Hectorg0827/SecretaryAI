import { describe, expect, it } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { renderToStaticMarkup } from 'react-dom/server';
import { ASSISTANT_NAME, BRAND_LABELS, PLATFORM_NAME } from './brand';
import { translate } from './i18n';
import { LolaGlyph } from '../components/lola/LolaGlyph';

const read = (path: string) => readFileSync(resolve(process.cwd(), path), 'utf8');

describe('Lion BI platform / Lola assistant brand hierarchy', () => {
  it('keeps the names separate, with a single platform app title', () => {
    expect(PLATFORM_NAME).toBe('Lion BI');
    expect(ASSISTANT_NAME).toBe('Lola');
    expect(BRAND_LABELS.home).toBe('Home');
    expect(BRAND_LABELS.assistant).toBe('Lola');
    expect(read('index.html')).toContain('<title>Lion BI</title>');
    const manifest = JSON.parse(read('public/manifest.json')) as { name: string; short_name: string };
    expect(manifest.name).toBe('Lion BI');
    expect(manifest.short_name).toBe('Lion BI');
  });

  it('preserves one corporate brand in navigation and gives Lola a separate home identity', () => {
    const home = read('src/pages/LolaHome.tsx');
    // Lola is introduced by the orb and by name; the page has no second wordmark.
    expect(home).toContain('<LolaOrb');
    expect(translate('en', 'home.lead')).toContain("I'm Lola");
    expect(home).not.toContain('<LionBrand showSubtitle={false} />');
    expect(home).not.toContain('LION BI <span>/</span> LOLA');
    expect(home).toContain('BRAND_LABELS.voiceGreeting');
    const sidebar = read('src/components/layout/Sidebar.tsx');
    const navigation = read('src/lib/navigation.ts');
    expect(navigation).toContain('label: BRAND_LABELS.home');
    expect(navigation).not.toContain("to: '/chat'");
    expect(sidebar).toContain('<LionBrand />');
    expect(sidebar).not.toContain("to: '/chat'");
    expect(read('src/App.tsx')).toContain('<LolaFloatingAssistant />');
  });

  it('uses the official transparent brand in the shared web lockup and browser icon', () => {
    const brand = read('src/components/lola/LionBrand.tsx');
    expect(brand).toContain('/brand/lion-bi-official.webp');
    expect(brand).toContain('aria-label="Lion BI home"');
    expect(read('src/App.tsx')).toContain('<LionBrand />');
    expect(read('index.html')).toContain('/brand/lion-bi-official-icon.webp');
    expect(read('public/manifest.json')).toContain('/brand/lion-bi-official-icon.webp');
  });

  it('uses a bespoke orbital assistant mark rather than a stock sparkle for identity', () => {
    const svg = renderToStaticMarkup(<LolaGlyph size={18} />);
    expect(svg).toContain('<svg');
    expect(svg).toContain('<linearGradient');
    expect(svg).toContain('aria-hidden="true"');
    const assistant = read('src/components/layout/InlineAssistant.tsx');
    expect(assistant).toContain('Ask Lola');
    expect(assistant).not.toContain('AI Assistant');
  });
});
