import React, { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import clsx from 'clsx';
import { TrendingUp, TrendingDown, AlertTriangle, Clock, Search, Users } from 'lucide-react';
import { api, Account } from '../lib/api';
import { clearViewCache, readViewCache, writeViewCache } from '../lib/viewCache';
import { currentLang, formatDate, tl, useT } from '../lib/i18n';
import { isQuickBooksNotConnected } from '../lib/quickbooks';
import { ConnectQuickBooks } from '../components/ui/ConnectQuickBooks';
import { Badge } from '../components/ui/Badge';
import { AccountDetail } from '../components/accounts/AccountDetail';

const HEALTH_CFG = {
  healthy: { label: ['Healthy', 'Saludable'], icon: TrendingUp,    color: 'text-emerald-600', bg: 'bg-emerald-50' },
  slowing: { label: ['Slowing', 'Bajando'], icon: TrendingDown,  color: 'text-amber-600',   bg: 'bg-amber-50'   },
  at_risk: { label: ['At Risk', 'En riesgo'], icon: AlertTriangle,  color: 'text-orange-600',  bg: 'bg-orange-50'  },
  dormant: { label: ['Dormant', 'Inactivo'], icon: Clock,           color: 'text-red-600',     bg: 'bg-red-50'     },
  unknown: { label: ['Unknown', 'Sin datos'], icon: Users,            color: 'text-slate-500',   bg: 'bg-slate-50'   },
} as const;

const FILTERS = ['all', 'healthy', 'slowing', 'at_risk', 'dormant', 'unknown'] as const;

function fmt(n: number | null | undefined): string {
  if (n == null) return '—';
  if (n >= 1_000_000) return `$${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 1_000)     return `$${(n / 1_000).toFixed(0)}k`;
  return `$${n.toFixed(0)}`;
}

function AccountRow({ account, onClick }: { account: Account; onClick: () => void }) {
  const cfg  = HEALTH_CFG[account.health_status] ?? HEALTH_CFG.unknown;
  const Icon = cfg.icon;

  return (
    <tr
      onClick={onClick}
      className="hover:bg-slate-50 transition-colors group cursor-pointer"
    >
      <td className="px-5 py-3.5">
        <div className="flex items-center gap-3">
          <div className={clsx('w-8 h-8 rounded-lg flex items-center justify-center flex-shrink-0', cfg.bg)}>
            <Icon size={14} className={cfg.color} />
          </div>
          <div>
            <div className="text-sm font-semibold text-slate-800">{account.name}</div>
            <div className="text-xs text-slate-400">{account.email}</div>
          </div>
        </div>
      </td>
      <td className="px-5 py-3.5">
        <Badge variant={account.health_status === 'unknown' ? 'low' : account.health_status as any} label={tl(cfg.label[0], cfg.label[1])} />
      </td>
      <td className="px-5 py-3.5 text-sm text-slate-600 font-medium">{fmt(account.current_balance)}</td>
      <td className="px-5 py-3.5 text-sm text-slate-600">{fmt(account.avg_order_value)}</td>
      <td className="px-5 py-3.5 text-sm text-slate-400">
        {account.last_order_date
          ? formatDate(currentLang(), account.last_order_date.slice(0, 10))
          : '—'}
      </td>
      <td className="px-5 py-3.5 text-xs text-slate-400">{account.assigned_rep ?? '—'}</td>
    </tr>
  );
}

export function Accounts() {
  useT();
  const cached = readViewCache<{ accounts: Account[]; total: number }>('accounts:list');
  const [accounts, setAccounts]           = useState<Account[]>(() => cached?.accounts ?? []);
  const [loading,  setLoading]            = useState(() => cached === null);
  const [loadError, setLoadError]          = useState(false);
  const [needsQuickBooks, setNeedsQuickBooks] = useState(false);
  const [reload, setReload]               = useState(0);
  const [total, setTotal]                 = useState<number | null>(() => cached?.total ?? null);
  const [search,   setSearch]             = useState('');
  const [selectedAccount, setSelected]    = useState<Account | null>(null);
  const [params, setParams]               = useSearchParams();
  const filter = (params.get('filter') ?? 'all') as typeof FILTERS[number];

  useEffect(() => {
    let current = true;
    const warm = reload === 0 && readViewCache<{ accounts: Account[]; total: number }>('accounts:list') !== null;
    if (!warm) setLoading(true);
    setLoadError(false);
    setNeedsQuickBooks(false);
    api.accounts.list()
      .then((r) => {
        if (!r || !Array.isArray(r.accounts) || !Number.isSafeInteger(r.total) || r.total < r.accounts.length) {
          throw new Error('Incomplete account list');
        }
        writeViewCache('accounts:list', { accounts: r.accounts, total: r.total });
        if (current) {
          setAccounts(r.accounts);
          setTotal(r.total);
        }
      })
      .catch((error: unknown) => {
        clearViewCache('accounts:list');
        if (current) {
          setNeedsQuickBooks(isQuickBooksNotConnected(error));
          setAccounts([]);
          setTotal(null);
          setLoadError(true);
        }
      })
      .finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [reload]);

  const filtered = accounts.filter((a) => {
    const matchFilter = filter === 'all' || a.health_status === filter;
    const matchSearch = !search || a.name.toLowerCase().includes(search.toLowerCase()) || (a.email ?? '').toLowerCase().includes(search.toLowerCase());
    return matchFilter && matchSearch;
  });

  const counts = FILTERS.reduce((acc, f) => ({
    ...acc,
    [f]: f === 'all' ? accounts.length : accounts.filter((a) => a.health_status === f).length,
  }), {} as Record<string, number>);

  return (
    <div className="flex h-full bg-slate-50 overflow-hidden">
    <div className="flex flex-col flex-1 min-w-0 overflow-hidden">
      {/* Header */}
      <div className="border-b border-line bg-white px-4 py-5 sm:px-7">
        <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight text-ink">{tl('Accounts', 'Clientes')}</h1>
            <p className="mt-1 text-sm text-muted">{loading ? tl('Loading accounts…', 'Cargando clientes…') : loadError ? tl('Account count unavailable', 'Cantidad de clientes no disponible') : `${total ?? accounts.length} ${tl('total accounts', 'clientes en total')}${total !== null && total > accounts.length ? ` (${tl('showing first', 'se muestran los primeros')} ${accounts.length})` : ''}`}</p>
          </div>
          {/* Search */}
          <div className="relative">
            <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
            <input
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder={tl('Search accounts…', 'Buscar clientes…')}
              className="w-full rounded-xl border border-line-strong bg-white py-2.5 pl-9 pr-4 text-sm text-ink outline-none placeholder:text-muted focus:border-accent sm:w-64"
            />
          </div>
        </div>

        {/* Filter tabs */}
        <div className="mt-5 flex gap-2 overflow-x-auto whitespace-nowrap pb-2">
          {FILTERS.map((f) => (
            <button
              key={f}
              onClick={() => setParams(f === 'all' ? {} : { filter: f })}
              className={clsx(
                'px-3 py-1.5 text-xs font-medium rounded-lg transition-colors capitalize',
                filter === f
                  ? 'border border-accent bg-accent-soft text-accent-strong'
                  : 'border border-line bg-white text-muted hover:bg-hover',
              )}
            >
              {f === 'all' ? tl('All', 'Todos') : tl(HEALTH_CFG[f].label[0], HEALTH_CFG[f].label[1])} ({counts[f] ?? 0})
            </button>
          ))}
        </div>
      </div>

      {/* Table */}
      <div className="flex-1 overflow-auto">
        {loading ? (
          <div className="flex items-center justify-center h-40 text-slate-400 text-sm">{tl('Loading…', 'Cargando…')}</div>
        ) : needsQuickBooks ? (
          <ConnectQuickBooks />
        ) : loadError ? (
          <div role="alert" className="flex flex-col items-center justify-center h-40 gap-3 text-sm text-slate-600">
            <p>{tl('Accounts could not be loaded. Please try again.', 'No se pudieron cargar los clientes. Inténtelo de nuevo.')}</p>
            <button type="button" onClick={() => setReload((n) => n + 1)} className="px-4 py-2 rounded-lg border border-slate-300 hover:bg-slate-100">{tl('Try again', 'Intentar de nuevo')}</button>
          </div>
        ) : filtered.length === 0 ? (
          <div className="flex flex-col items-center justify-center h-40 text-slate-400">
            <Users size={24} className="mb-2 opacity-40" />
            <p className="text-sm">{tl('No accounts match this filter', 'Ningún cliente coincide con este filtro')}</p>
          </div>
        ) : (
          <table className="w-full">
            <thead className="bg-white border-b border-slate-100 sticky top-0">
              <tr>
                {[tl('Account', 'Cliente'), tl('Health', 'Estado'), tl('Balance', 'Saldo'), tl('Avg Order', 'Pedido promedio'), tl('Last Order', 'Último pedido'), tl('Rep', 'Vendedor')].map((h) => (
                  <th key={h} className="px-5 py-3 text-left text-xs font-semibold text-slate-400 uppercase tracking-wider">
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-50">
              {filtered.map((a) => <AccountRow key={a.id} account={a} onClick={() => setSelected(a)} />)}
            </tbody>
          </table>
        )}
      </div>
    </div>

      {/* Account detail drawer */}
      {selectedAccount && (
        <div className="fixed inset-y-0 right-0 z-30 w-full max-w-sm overflow-hidden border-l border-line bg-white shadow-2xl sm:w-96 lg:static lg:z-auto lg:flex-shrink-0">
          <AccountDetail
            account={selectedAccount}
            onClose={() => setSelected(null)}
            onRepChanged={(rep) => {
              const updated = { ...selectedAccount, ...rep };
              setSelected(updated);
              setAccounts((all) => all.map((a) => (a.id === updated.id ? updated : a)));
            }}
          />
        </div>
      )}
    </div>
  );
}
