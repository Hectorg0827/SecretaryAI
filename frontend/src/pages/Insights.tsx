import { useState, type ReactNode } from 'react';
import { Link, useParams } from 'react-router-dom';
import { ArrowUpRight, Search, LayoutGrid } from 'lucide-react';
import { useAuth } from '../hooks/useAuth';
import { tl, useT } from '../lib/i18n';
import { findInsight, insightsForRole, type InsightModule } from './insights/registry';
import { VerifiedOverview } from './insights/VerifiedOverview';
import { ReportStudio } from './insights/ReportStudio';
import { MyReports } from './insights/MyReports';
import { preferenceKey } from './insights/ReportCommandCenter';

function InsightIndex({ modules }: { modules: InsightModule[] }) {
  const { t } = useT();
  const [query, setQuery] = useState('');
  const [category, setCategory] = useState('');
  const categories = [...new Set(modules.map((mod) => mod.meta.group))];
  const needle = query.trim().toLocaleLowerCase();
  const visible = modules.filter(({ meta }) =>
    (!category || meta.group === category) &&
    (!needle || [meta.title, meta.description, meta.group].some((value) => value.toLocaleLowerCase().includes(needle))));
  const groups = new Map<string, InsightModule[]>();
  for (const mod of visible) {
    groups.set(mod.meta.group, [...(groups.get(mod.meta.group) ?? []), mod]);
  }
  return (
    <div role="region" aria-labelledby="report-library-heading" tabIndex={0}
      className="mx-auto h-full min-h-0 w-full max-w-[1440px] space-y-5 overflow-y-auto p-4 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-slate-700 sm:p-6">
      <header>
        <h1 id="report-library-heading" className="flex items-center gap-2 text-2xl font-bold tracking-tight text-slate-900">
          <LayoutGrid size={22} className="text-amber-700" aria-hidden="true" /> {t('nav.insights')}
        </h1>
        <p className="mt-1 text-sm text-slate-600">
          {tl('Advisory analysis of your business. Every result needs human review; nothing here sends, orders or changes anything.',
            'Análisis de su negocio. Cada resultado requiere revisión humana; aquí no se envía, ordena ni cambia nada.')}
        </p>
      </header>
      <div className="flex flex-wrap items-end gap-3 rounded-xl border border-slate-200 bg-white p-4">
        <label className="min-w-0 flex-1 basis-56 space-y-1 text-sm font-medium text-slate-700">
          <span>{tl('Find a report', 'Buscar un informe')}</span>
          <span className="flex items-center gap-2 rounded-lg border border-slate-300 px-3 focus-within:ring-2 focus-within:ring-slate-500">
            <Search size={17} className="shrink-0 text-slate-500" aria-hidden="true" />
            <input type="search" value={query} onChange={(event) => setQuery(event.target.value)}
              placeholder={tl('Search by name or topic', 'Buscar por nombre o tema')}
              className="min-h-10 w-full min-w-0 bg-transparent text-sm outline-none" />
          </span>
        </label>
        <label className="space-y-1 text-sm font-medium text-slate-700">
          <span>{tl('Category', 'Categoría')}</span>
          <select value={category} onChange={(event) => setCategory(event.target.value)}
            className="block min-h-10 max-w-full rounded-lg border border-slate-300 bg-white px-3 text-sm">
            <option value="">{tl('All categories', 'Todas las categorías')}</option>
            {categories.map((group) => <option key={group} value={group}>{group}</option>)}
          </select>
        </label>
        <p className="pb-2 text-xs text-slate-600" role="status">
          {visible.length} {tl('reports available', 'informes disponibles')}
        </p>
      </div>
      {modules.length === 0 && <p className="text-sm text-slate-600">{tl('No insights are available for your role.', 'No hay análisis disponibles para su función.')}</p>}
      {modules.length > 0 && visible.length === 0 && <p className="text-sm text-slate-600">{tl('No matching reports.', 'No hay informes que coincidan.')}</p>}
      {[...groups.entries()].map(([group, items]) => (
        <section key={group} aria-label={group} className="overflow-hidden rounded-xl border border-slate-200 bg-white">
          <h2 className="border-b border-slate-100 px-4 py-3 text-xs font-semibold uppercase tracking-wide text-slate-600">{group}</h2>
          <div className="divide-y divide-slate-100">
            {items.map(({ meta }) => (
              <Link key={meta.slug} to={`/insights/${meta.slug}`}
                className="flex min-h-14 items-center justify-between gap-4 px-4 py-3 hover:bg-slate-50 focus-visible:outline-2 focus-visible:outline-slate-700">
                <div className="min-w-0">
                  <div className="text-sm font-semibold text-slate-900">{meta.title}</div>
                  <div className="mt-0.5 text-xs leading-relaxed text-slate-600">{meta.description}</div>
                </div>
                <ArrowUpRight size={16} className="shrink-0 text-slate-500" aria-hidden="true" />
              </Link>
            ))}
          </div>
        </section>
      ))}
    </div>
  );
}

function ScopedReportRegion({ children }: { children: ReactNode }) {
  return <div role="region" aria-label={tl('Verified reports', 'Informes verificados')} tabIndex={0}
    className="h-full min-h-0 overflow-y-auto focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-slate-700">{children}</div>;
}

export function Insights({ verified = false }: { verified?: boolean }) {
  const { slug } = useParams();
  const { role, canViewFinancials } = useAuth();
  useT();

  // Verified sessions never mount legacy company-wide report modules.
  const identity = preferenceKey(localStorage.getItem('secretary_token') ?? '');
  if (verified) {
    if (canViewFinancials && (!slug || slug === 'secure-overview')) {
      return <ScopedReportRegion><VerifiedOverview key={identity ?? role} identity={identity} /></ScopedReportRegion>;
    }
    return <ScopedReportRegion><ReportStudio key={identity ?? role} /></ScopedReportRegion>;
  }
  if (!slug) return <InsightIndex modules={insightsForRole(role)} />;
  if (slug === 'secure-overview' && canViewFinancials) return <ScopedReportRegion><VerifiedOverview key={identity ?? role} identity={identity} /></ScopedReportRegion>;
  if (slug === 'report-studio') return <ScopedReportRegion><ReportStudio key={identity ?? role} /></ScopedReportRegion>;
  if (slug === 'my-reports') return <ScopedReportRegion><MyReports key={identity ?? role} modules={insightsForRole(role)} /></ScopedReportRegion>;

  const mod = findInsight(slug, role);
  if (!mod) {
    return (
      <div className="p-6 space-y-2">
        <p className="text-sm text-slate-600">{tl('This insight is not available for your role.', 'Este análisis no está disponible para su función.')}</p>
        <Link to="/insights" className="text-sm font-semibold text-slate-700 underline">{tl('Back to reports', 'Volver a informes')}</Link>
      </div>
    );
  }
  const Page = mod.default;
  return <Page />;
}

