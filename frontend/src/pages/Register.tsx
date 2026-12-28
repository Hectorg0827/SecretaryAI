import React, { useState } from 'react';
import { useNavigate, Link } from 'react-router-dom';
import { Loader2, AlertCircle, CheckCircle2 } from 'lucide-react';
import { LionBrand } from '../components/lola/LionBrand';
import { api } from '../lib/api';
import { useT } from '../lib/i18n';
import { syncLanguageWithServer } from '../lib/i18n/sync';
import { LanguageSwitcher } from '../components/i18n/LanguageSwitcher';

export function Register() {
  const navigate = useNavigate();
  const { t } = useT();

  const [companyName, setCompanyName] = useState('');
  const [fullName,    setFullName]    = useState('');
  const [email,       setEmail]       = useState('');
  const [password,    setPassword]    = useState('');
  const [confirm,     setConfirm]     = useState('');
  const [loading,     setLoading]     = useState(false);
  const [error,       setError]       = useState<string | null>(null);

  // Mirror backend/app/api/auth.py RegisterRequest, including bcrypt's 72-byte bound.
  const passwordLength = new TextEncoder().encode(password).length;
  const passwordValid = password.length >= 8 && passwordLength <= 72
    && /[A-Za-z]/.test(password) && /[0-9]/.test(password) && !password.includes('\0');
  const valid =
    companyName.trim().length > 0 &&
    fullName.trim().length > 0 &&
    /^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email.trim()) &&
    passwordValid &&
    password === confirm;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!valid) return;

    setLoading(true);
    setError(null);

    try {
      const data = await api.post<{ access_token: string; company_id: string; role: string }>(
        '/auth/register',
        { email: email.trim().toLowerCase(), password, company_name: companyName.trim(), full_name: fullName.trim() },
      );
      if (!data.access_token || !data.company_id || data.role !== 'owner') {
        throw new Error(t('register.errIncomplete'));
      }
      localStorage.setItem('secretary_token',     data.access_token);
      localStorage.setItem('secretary_company_id', data.company_id);
      localStorage.setItem('secretary_role',       data.role);
      void syncLanguageWithServer();
      navigate('/', { replace: true });
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : t('register.errGeneric'));
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-canvas flex items-center justify-center p-4">
      <div className="w-full max-w-sm">
        {/* Lion BI is the platform; Lola is introduced inside the signed-in experience. */}
        <div className="mb-8 flex flex-col items-center gap-4"><LionBrand /><LanguageSwitcher signedIn={false} /></div>

        {/* Card */}
        <div className="bg-white rounded-2xl border border-line p-8">
          <h1 className="text-xl font-bold text-slate-900 mb-1">{t('register.title')}</h1>
          <p className="text-sm text-slate-600 mb-6">{t('register.subtitle')}</p>

          <form onSubmit={handleSubmit} className="space-y-4">
            {error && (
              <div role="alert" className="flex items-center gap-2.5 bg-red-50 border border-red-200 text-red-700 rounded-lg px-3 py-2.5 text-sm">
                <AlertCircle size={14} className="flex-shrink-0" />
                {error}
              </div>
            )}

            <div>
              <label className="block text-xs font-semibold text-slate-600 mb-1.5" htmlFor="company">
                {t('register.company')}
              </label>
              <input
                id="company"
                type="text"
                required
                value={companyName}
                onChange={(e) => setCompanyName(e.target.value)}
                placeholder={t('register.companyPlaceholder')}
                className="w-full px-3.5 py-2.5 text-sm border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-400 focus:border-transparent placeholder-slate-500 bg-white"
              />
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-600 mb-1.5" htmlFor="fullname">
                {t('register.fullName')}
              </label>
              <input
                id="fullname"
                type="text"
                required
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                placeholder={t('register.fullNamePlaceholder')}
                className="w-full px-3.5 py-2.5 text-sm border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-400 focus:border-transparent placeholder-slate-500 bg-white"
              />
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-600 mb-1.5" htmlFor="email">
                {t('register.email')}
              </label>
              <input
                id="email"
                type="email"
                autoComplete="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder={t('register.emailPlaceholder')}
                className="w-full px-3.5 py-2.5 text-sm border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-400 focus:border-transparent placeholder-slate-500 bg-white"
              />
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-600 mb-1.5" htmlFor="password">
                {t('register.password')} <span className="text-slate-600 font-normal">{t('register.passwordRule')}</span>
              </label>
              <input
                id="password"
                type="password"
                autoComplete="new-password"
                required
                minLength={8}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="••••••••"
                className="w-full px-3.5 py-2.5 text-sm border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-400 focus:border-transparent placeholder-slate-500 bg-white"
              />
              {password && !passwordValid && (
                <p role="status" className="text-xs text-amber-800 mt-1">
                  {t('register.passwordInvalid')}
                </p>
              )}
            </div>

            <div>
              <label className="block text-xs font-semibold text-slate-600 mb-1.5" htmlFor="confirm">
                {t('register.confirm')}
              </label>
              <div className="relative">
                <input
                  id="confirm"
                  type="password"
                  autoComplete="new-password"
                  required
                  value={confirm}
                  onChange={(e) => setConfirm(e.target.value)}
                  placeholder="••••••••"
                  className="w-full px-3.5 py-2.5 text-sm border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-blue-400 focus:border-transparent placeholder-slate-500 bg-white"
                />
                {confirm && password === confirm && (
                  <CheckCircle2 size={15} className="absolute right-3 top-1/2 -translate-y-1/2 text-emerald-500" />
                )}
              </div>
              {confirm && password !== confirm && (
                <p role="status" className="text-xs text-amber-800 mt-1">{t('register.mismatch')}</p>
              )}
            </div>

            <button
              type="submit"
              disabled={loading || !valid}
              className="w-full flex items-center justify-center gap-2 bg-blue-600 hover:bg-blue-700 text-white font-semibold py-2.5 px-4 rounded-lg transition-colors disabled:opacity-50 disabled:cursor-not-allowed text-sm mt-2"
            >
              {loading && <Loader2 size={15} className="animate-spin" />}
              {loading ? t('register.creating') : t('register.create')}
            </button>
          </form>

          <p className="text-xs text-slate-600 text-center mt-6">
            {t('register.haveAccount')}{' '}
            <Link to="/login" className="text-blue-600 hover:underline font-medium">
              {t('register.signIn')}
            </Link>
          </p>
        </div>

        <p className="text-xs text-muted text-center mt-6">
          {t('register.footer')}
        </p>
      </div>
    </div>
  );
}
