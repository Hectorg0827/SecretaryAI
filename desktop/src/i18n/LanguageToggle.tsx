import { useT, type Lang } from './index';
import { chooseLanguage } from './sync';

/**
 * Small English / Español toggle for the desktop companion. On the login
 * screen (signedIn=false) the choice is kept as pending and saved to the
 * profile right after sign-in; on the dashboard it is saved immediately and
 * `onSaveResult` reports whether the server accepted it.
 */
export function LanguageToggle({ signedIn, onSaveResult }: {
  signedIn: boolean;
  onSaveResult?: (saved: boolean) => void;
}) {
  const { t, lang } = useT();
  const pick = async (code: Lang) => {
    if (code === lang) return;
    const saved = await chooseLanguage(code, { signedIn });
    if (signedIn) onSaveResult?.(saved);
  };
  return (
    <div role="group" aria-label={t('lang.label')} style={{ display: 'inline-flex', gap: 4 }}>
      {(['en', 'es'] as const).map((code) => (
        <button key={code} type="button" lang={code} aria-pressed={lang === code} onClick={() => { void pick(code); }}
          style={{
            background: lang === code ? '#6366f1' : 'transparent', color: lang === code ? '#fff' : '#cbd5e1',
            border: '1px solid #334155', borderRadius: 999, padding: '3px 9px', fontSize: 11, cursor: 'pointer',
          }}>
          {code === 'en' ? 'English' : 'Español'}
        </button>
      ))}
    </div>
  );
}
