import { Link, useParams } from 'react-router-dom';
import { useAuth } from '../hooks/useAuth';
import { findInsight, insightsForRole } from './insights/registry';
import { VerifiedOverview } from './insights/VerifiedOverview';
import { ReportStudio } from './insights/ReportStudio';
import { MyReports } from './insights/MyReports';
import { preferenceKey, ReportCommandCenter } from './insights/ReportCommandCenter';
import { tl, useT } from '../lib/i18n';

export function Insights({verified = false}: {verified?: boolean}) {
  useT();
  const { slug } = useParams();
  const { role, canViewFinancials } = useAuth();
  // Never mount the company-wide library or its data hooks for a verified session.
  // Existing bookmarks open the current user's scoped builder without old filters.
  if (verified) {
    const identity = preferenceKey(localStorage.getItem('secretary_token') ?? '');
    if (canViewFinancials && (!slug || slug === 'secure-overview')) {
      return <VerifiedOverview key={identity ?? role} identity={identity} />;
    }
    return <ReportStudio key={identity ?? role} />;
  }
  if (!slug) return <ReportCommandCenter key={preferenceKey(localStorage.getItem('secretary_token') ?? '') ?? role} modules={insightsForRole(role)} role={role} />;

  if (slug === 'secure-overview') { const identity=preferenceKey(localStorage.getItem('secretary_token') ?? ''); return <VerifiedOverview key={identity ?? role} identity={identity} />; }
  if (slug === 'report-studio') return <ReportStudio key={preferenceKey(localStorage.getItem('secretary_token') ?? '') ?? role} />;
  if (slug === 'my-reports') return <MyReports key={preferenceKey(localStorage.getItem('secretary_token') ?? '') ?? role} modules={insightsForRole(role)} />;
  const mod = findInsight(slug, role);
  if (!mod) {
    return (
      <div className="p-6 space-y-2">
        <p className="text-sm text-slate-600">{tl('This insight is not available for your role.', 'Este informe no está disponible para tu rol.')}</p>
        <Link to="/insights" className="text-sm font-semibold text-slate-700 underline">{tl('Back to command center', 'Volver al centro de control')}</Link>
      </div>
    );
  }
  const Page = mod.default;
  return <Page />;
}
