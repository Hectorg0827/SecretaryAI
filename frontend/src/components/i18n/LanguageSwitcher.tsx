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
  tone = 'dark',
  className = '',
}: {
  signedIn?: boolean;
  tone?: 'dark' | 'light';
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

  const base = tone === 'dark'
    ? 'border-[#3a4862] bg-[#131c30] text-[#d3c6a9]'
    : 'border-slate-200 bg-white text-slate-700';
  const active = tone === 'dark' ? 'bg-[#e3c18d] text-[#151b2a]' : 'bg-slate-900 text-white';

  return (
    <div role="group" aria-label={t('language.label')}
      className={`inline-flex items-center rounded-full border p-0.5 text-[11px] ${base} ${className}`}>
      {LANGUAGES.map(({ code, label }) => (
        <button
          key={code}
          type="button"
          lang={code}
          aria-pressed={lang === code}
          onClick={() => { void pick(code); }}
          className={`rounded-full px-2.5 py-1 font-semibold transition-colors ${lang === code ? active : 'hover:opacity-80'}`}
        >
          {label}
        </button>
      ))}
    </div>
  );
}
