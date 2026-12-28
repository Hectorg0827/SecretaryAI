import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useAuth } from '../hooks/useAuth';
import { useServerModules } from '../lib/modules';
import { areasForRole, switchedOffPages } from '../lib/navigation';
import { useT } from '../lib/i18n';
import { insightsForRole } from './insights/registry';

interface Tool { to: string; title: string; description: string }

const plain = (value: string) => value.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();

/** Everything this person can open, in one searchable place. */
export function AllTools() {
  const { role } = useAuth();
  const { modules, loaded } = useServerModules();
  const { t } = useT();
  const [query, setQuery] = useState('');

  const sections: { id: string; title: string; tools: Tool[] }[] = areasForRole(role, modules)
    .filter((area) => area.id !== 'home')
    .map((area) => ({
      id: area.id,
      title: t(area.labelKey),
      tools: area.pages.map((page) => ({ to: page.to, title: t(page.labelKey), description: t(page.descriptionKey) })),
    }));
  const reports = insightsForRole(role).map(({ meta }) => ({
    to: `/insights/${meta.slug}`, title: meta.title, description: meta.description,
  }));
  if (reports.length) sections.push({ id: 'all-reports', title: t('tools.everyReport'), tools: reports });

  const words = plain(query).split(/\s+/).filter(Boolean);
  const shown = sections
    .map((section) => ({
      ...section,
      tools: section.tools.filter((tool) => {
        const haystack = plain(`${section.title} ${tool.title} ${tool.description}`);
        return words.every((word) => haystack.includes(word));
      }),
    }))
    .filter((section) => section.tools.length > 0);
  const off = loaded && !words.length ? switchedOffPages(role, modules) : [];
  const count = shown.reduce((sum, section) => sum + section.tools.length, 0);

  return (
    <div className="h-full overflow-y-auto">
      <div className="mx-auto max-w-5xl space-y-8 px-4 py-6 sm:px-8 sm:py-8">
        <header className="space-y-4">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight text-ink">{t('nav.allTools')}</h1>
            <p className="mt-1 text-sm text-muted">{t('tools.intro')}</p>
          </div>
          <label className="block">
            <span className="sr-only">{t('tools.search')}</span>
            <input type="search" value={query} onChange={(event) => setQuery(event.target.value)}
              placeholder={t('tools.search')} autoComplete="off"
              className="h-11 w-full max-w-md rounded-lg border border-line-strong bg-white px-3 text-sm" />
          </label>
          <p className="sr-only" role="status">{words.length ? t('tools.found', { count }) : ''}</p>
        </header>

        {shown.length === 0 && <p className="text-sm text-muted">{t('tools.none')}</p>}

        {shown.map((section) => (
          <section key={section.id} aria-labelledby={`tools-${section.id}`}>
            <h2 id={`tools-${section.id}`} className="border-b border-line pb-2 text-sm font-semibold text-ink">{section.title}</h2>
            <ul className="grid gap-x-8 sm:grid-cols-2">
              {section.tools.map((tool) => (
                <li key={tool.to} className="border-b border-line">
                  <Link to={tool.to} className="group block h-full rounded px-1 py-3">
                    <span className="block text-sm font-medium text-ink group-hover:text-accent">{tool.title}</span>
                    <span className="mt-0.5 block text-[13px] leading-snug text-muted">{tool.description}</span>
                  </Link>
                </li>
              ))}
            </ul>
          </section>
        ))}

        {off.length > 0 && (
          <section aria-labelledby="tools-off">
            <h2 id="tools-off" className="border-b border-line pb-2 text-sm font-semibold text-ink">{t('tools.off')}</h2>
            <p className="pt-3 text-[13px] text-muted">{t('tools.offNote')}</p>
            <ul className="grid gap-x-8 sm:grid-cols-2">
              {off.map((page) => (
                <li key={page.to} className="px-1 py-3">
                  <span className="block text-sm font-medium text-muted">{t(page.labelKey)}</span>
                  <span className="mt-0.5 block text-[13px] leading-snug text-muted">{t(page.descriptionKey)}</span>
                </li>
              ))}
            </ul>
          </section>
        )}
      </div>
    </div>
  );
}
