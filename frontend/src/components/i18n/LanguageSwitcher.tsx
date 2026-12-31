import toast from 'react-hot-toast';
import { LANGUAGES, translate, useT, type Lang } from '../../lib/i18n';
import { chooseLanguage } from '../../lib/i18n/sync';

/**
 * English / Español toggle. `signedIn` saves the choice to the person's
 * profile (so Lola and the morning briefing follow it); on the login page it
 * is kept on this device and pushed to the profile after sign-in.
 */
export function LanguageSwitcher({
  signedIn = true,
  className = '',
}: {
  signedIn?: boolean;
  className?: string;
}) {
  const { t, lang } = useT();

  const pick = async (code: Lang) => {
    if (code === lang) return;
    const saved = await chooseLanguage(code, { signedIn });
    if (signedIn) {
      if (saved) toast.success(translate(code, 'language.saved'));
      else toast.error(translate(code, 'language.saveFailed'));
    }
  };

  return (
    <div role="group" aria-label={t('language.label')}
      className={`inline-flex items-center rounded-full border p-0.5 border-line bg-white text-[11px] text-muted ${className}`}>
      {LANGUAGES.map(({ code, label }) => (
        <button
          key={code}
          type="button"
          lang={code}
          aria-pressed={lang === code}
          onClick={() => { void pick(code); }}
          className={`rounded-full px-2.5 py-1 font-semibold transition-colors ${lang === code ? 'bg-accent text-white' : 'hover:text-ink'}`}
        >
          {label}
        </button>
      ))}
    </div>
  );
}
