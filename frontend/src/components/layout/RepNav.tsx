/** The five places a sales rep uses most, at the bottom of a phone screen. */
import { BarChart3, CalendarCheck, MapPin, ShoppingCart, Store } from 'lucide-react';
import { Link, useLocation } from 'react-router-dom';
import { useAuth } from '../../hooks/useAuth';
import { tl, useT } from '../../lib/i18n';

export function RepNav() {
  const { role } = useAuth();
  const { pathname, search } = useLocation();
  useT();
  if (role !== 'sales_rep') return null;
  const params = new URLSearchParams(search);
  const tab = pathname === '/sales-desk' ? params.get('tab') : null;
  const prospects = tab === 'field' && params.get('view') === 'prospecting';
  const items = [
    { to: '/', on: pathname === '/' || pathname === '/plan-day', label: tl('My Day', 'Mi día'), Icon: CalendarCheck },
    { to: '/sales-desk?tab=field&view=customers', on: tab === 'field' && !prospects, label: tl('Customers', 'Clientes'), Icon: Store },
    { to: '/sales-desk?tab=entry', on: tab === 'entry', label: tl('Order', 'Pedido'), Icon: ShoppingCart },
    { to: '/sales-desk?tab=field&view=prospecting', on: prospects, label: tl('Prospects', 'Prospectos'), Icon: MapPin },
    { to: '/sales-desk?tab=scorecards&period=mtd', on: tab === 'scorecards', label: tl('My Numbers', 'Mis números'), Icon: BarChart3 },
  ];
  return <nav aria-label={tl('Sales shortcuts', 'Accesos de ventas')} className="grid shrink-0 grid-cols-5 border-t border-line bg-white pb-[env(safe-area-inset-bottom)] md:hidden">
    {items.map(({ to, on, label, Icon }) => <Link key={to} to={to} aria-current={on ? 'page' : undefined}
      className={`flex min-h-16 flex-col items-center justify-center gap-1 text-center text-[11px] font-semibold ${on ? 'text-accent' : 'text-muted'}`}><Icon size={22} aria-hidden="true" />{label}</Link>)}
  </nav>;
}
