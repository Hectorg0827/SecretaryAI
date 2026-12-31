import { useEffect, useRef } from 'react';
import { Link, useLocation } from 'react-router-dom';
import { useAuth } from '../../hooks/useAuth';
import { useServerModules } from '../../lib/modules';
import { areasForRole, findPage } from '../../lib/navigation';
import { useT } from '../../lib/i18n';

/** The other screens in the area you are in. Hidden when there is only one. */
export function AreaTabs() {
  const { role } = useAuth();
  const { modules } = useServerModules();
  const { t } = useT();
  const { pathname } = useLocation();
  const current = useRef<HTMLAnchorElement>(null);
  const match = findPage(areasForRole(role, modules), pathname);

  // On a phone the open tab may sit outside the visible strip.
  useEffect(() => {
    const tab = current.current;
    const strip = tab?.parentElement;
    if (tab && strip) strip.scrollLeft = tab.offsetLeft - 16;
  }, [pathname]);

  if (!match || match.area.pages.length < 2) return null;
  return (
    <nav className="lion-area-tabs" aria-label={t('shell.areaTabs', { area: t(match.area.labelKey) })}>
      {match.area.pages.map((page) => {
        const active = page.to === match.page.to;
        return (
          <Link key={page.to} to={page.to} ref={active ? current : undefined}
            aria-current={active ? 'page' : undefined}>{t(page.labelKey)}</Link>
        );
      })}
    </nav>
  );
}
