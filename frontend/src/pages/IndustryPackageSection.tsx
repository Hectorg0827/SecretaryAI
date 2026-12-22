import { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { useT, type TranslationKey } from '../lib/i18n';

export type IndustryPackage = { slug: string; name: string; description: string; business_model: string };
export type IndustryPackageState = {
  industry_module: string;
  stored_value_valid: boolean;
  available: IndustryPackage[];
};

export const INDUSTRY_PACKAGE_PATH = '/api/settings/industry-module';

/** Plain-language names for the packages the server registers today. A new
 * package the web app does not know yet still shows, with the server's text. */
const KNOWN: Record<string, { name: TranslationKey; description: TranslationKey }> = {
  wholesale_distribution: {
    name: 'settings.industry.wholesale_distribution.name',
    description: 'settings.industry.wholesale_distribution.description',
  },
  food_import: {
    name: 'settings.industry.food_import.name',
    description: 'settings.industry.food_import.description',
  },
};

/** Owner-only: choose which industry package Lola uses for this company. */
export function IndustryPackageSection() {
  const { t } = useT();
  const [state, setState] = useState<IndustryPackageState | null>(null);
  const [selected, setSelected] = useState('');
  const [loadError, setLoadError] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  useEffect(() => {
    let alive = true;
    api.get<IndustryPackageState>(INDUSTRY_PACKAGE_PATH)
      .then((data) => {
        if (!alive) return;
        setState(data);
        setSelected(data.industry_module);
      })
      .catch(() => { if (alive) setLoadError(true); });
    return () => { alive = false; };
  }, []);

  if (!state) {
    return (
      <div className="rounded-xl border border-slate-200 bg-white p-5 text-sm" role={loadError ? 'alert' : undefined}>
        {loadError ? t('settings.industry.loadFailed') : t('common.loading')}
      </div>
    );
  }

  const save = async () => {
    setSaving(true); setError(''); setNotice('');
    try {
      const saved = await api.put<{ industry_module: string }>(INDUSTRY_PACKAGE_PATH, { industry_module: selected });
      setState({ ...state, industry_module: saved.industry_module, stored_value_valid: true });
      setNotice(t('settings.industry.saved'));
    } catch {
      setError(t('settings.industry.saveFailed'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <section aria-label={t('settings.tab.industry')} className="rounded-xl border border-slate-100 bg-white shadow-sm p-5 space-y-4">
      <div>
        <h2 className="text-sm font-semibold text-slate-800">{t('settings.industry.title')}</h2>
        <p className="text-xs text-slate-500 mt-1">{t('settings.industry.hint')}</p>
      </div>
      {!state.stored_value_valid && (
        <p role="alert" className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
          {t('settings.industry.staleValue')}
        </p>
      )}
      <fieldset className="space-y-2">
        <legend className="sr-only">{t('settings.industry.title')}</legend>
        {state.available.map((pkg) => {
          const known = KNOWN[pkg.slug];
          const name = known ? t(known.name) : pkg.name;
          const description = known ? t(known.description) : pkg.description;
          const current = pkg.slug === state.industry_module;
          return (
            <label
              key={pkg.slug}
              className={`flex items-start gap-3 rounded-lg border p-3 cursor-pointer ${
                selected === pkg.slug ? 'border-slate-800 bg-slate-50' : 'border-slate-200'}`}
            >
              <input
                type="radio"
                name="industry-package"
                value={pkg.slug}
                checked={selected === pkg.slug}
                onChange={() => { setSelected(pkg.slug); setNotice(''); }}
                className="mt-1"
              />
              <span>
                <span className="block text-sm font-medium text-slate-800">
                  {name}
                  {current && (
                    <span className="ml-2 text-[11px] font-semibold px-2 py-0.5 rounded-full bg-emerald-100 text-emerald-700">
                      {t('settings.industry.current')}
                    </span>
                  )}
                </span>
                <span className="block text-xs text-slate-500 mt-0.5">{description}</span>
              </span>
            </label>
          );
        })}
      </fieldset>
      {error && <p role="alert" className="text-xs text-red-700">{error}</p>}
      {notice && <p role="status" className="text-xs text-emerald-700">{notice}</p>}
      <button
        type="button"
        onClick={save}
        disabled={saving || !selected || (selected === state.industry_module && state.stored_value_valid)}
        className="px-4 py-2 rounded-lg text-sm font-semibold bg-slate-800 text-white disabled:opacity-50"
      >
        {saving ? t('common.saving') : t('common.save')}
      </button>
    </section>
  );
}
