import { useLanguageStore, useT, type Lang } from './index';

/** Small English / Español toggle for the desktop companion. */
export function LanguageToggle({ onChange }: { onChange?: (lang: Lang) => void }) {
  const { t, lang } = useT();
  const setLang = useLanguageStore((s) => s.setLang);
  const pick = (code: Lang) => { setLang(code); onChange?.(code); };
  return (
    <div role="group" aria-label={t('lang.label')} style={{ display: 'inline-flex', gap: 4 }}>
      {(['en', 'es'] as const).map((code) => (
        <button key={code} type="button" lang={code} aria-pressed={lang === code} onClick={() => pick(code)}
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
