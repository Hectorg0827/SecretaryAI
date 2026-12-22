import type { Finding } from '../../lib/alertActions';
import { safeFindingHref } from '../../lib/alertActions';
import { useT } from '../../lib/i18n';

/** Every finding in 2–3 short lines plus where it came from. */
export function FindingLines({ finding }: { finding: Finding }) {
  const { t } = useT();
  return (
    <div className="space-y-0.5 text-xs text-slate-600" data-testid="finding-lines">
      <p className="text-slate-800">{finding.what_happened}</p>
      <p><span className="font-semibold">{t('finding.whyItMatters')}</span> {finding.why_it_matters}</p>
      <p><span className="font-semibold">{t('finding.suggestedStep')}</span> {finding.suggested_step}</p>
      {finding.needs_human_confirmation && (
        <p role="note" className="mt-1 rounded bg-amber-100 px-2 py-1 font-semibold text-amber-900">
          {finding.confirmation_note ?? t('finding.needsConfirmation')}
        </p>
      )}
      <p className="flex flex-wrap gap-2 pt-0.5">
        {finding.sources.map((source) => {
          const href = safeFindingHref(source.url);
          if (!href) return null;
          const external = source.kind === 'official';
          return (
            <a key={`${source.kind}:${source.url}`} href={href}
              className="text-blue-700 underline underline-offset-2"
              {...(external ? { target: '_blank', rel: 'noopener noreferrer' } : {})}>
              {source.label}
            </a>
          );
        })}
      </p>
    </div>
  );
}
