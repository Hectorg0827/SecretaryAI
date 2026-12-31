import React, { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import clsx from 'clsx';
import { TrendingUp, TrendingDown, AlertTriangle, Clock, Search, Users } from 'lucide-react';
import { api, Account } from '../lib/api';
import { clearViewCache, readViewCache, writeViewCache } from '../lib/viewCache';
import { currentLang, formatDate, tl, useT } from '../lib/i18n';
import { isQuickBooksNotConnected } from '../lib/quickbooks';
import { ConnectQuickBooks } from '../components/ui/ConnectQuickBooks';
import { useAuth } from '../hooks/useAuth';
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

function AccountRow({ account, onClick, checked, onCheck }: { account: Account; onClick: () => void; checked: boolean; onCheck?: () => void }) {
  const cfg  = HEALTH_CFG[account.health_status] ?? HEALTH_CFG.unknown;
  const Icon = cfg.icon;

  return (
    <tr
      onClick={onClick}
      className="hover:bg-slate-50 transition-colors group cursor-pointer"
    >
      {onCheck && <td className="w-12 pl-4" onClick={(e) => e.stopPropagation()}>
        <label className="flex h-11 w-11 cursor-pointer items-center justify-center"><input type="checkbox" className="h-5 w-5" checked={checked} onChange={onCheck}
          aria-label={tl(`Select ${account.name}`, `Seleccionar ${account.name}`)} /></label></td>}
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

/** Owners and managers: give every selected customer to one rep in a single step. */
function AssignBar({ selected, onDone, onClear }: { selected: Account[]; onDone: (rep: { assigned_rep_id: string | null; assigned_rep: string | null }) => void; onClear: () => void }) {
  const [reps, setReps] = useState<{ id: string; name: string }[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [rep, setRep] = useState('');
  const [state, setState] = useState<'idle' | 'confirm' | 'busy'>('idle');
  const [error, setError] = useState('');
  useEffect(() => {
    let current = true;
    api.accounts.reps().then((r) => { if (current) setReps(Array.isArray(r?.reps) ? r.reps : []); }).catch(() => { if (current) setFailed(true); });
    return () => { current = false; };
  }, []);
  // A changed selection or rep needs a fresh yes.
  useEffect(() => { setState((s) => (s === 'busy' ? s : 'idle')); }, [selected.length, rep]);
  const target = rep === 'none' ? null : rep;
  const moving = selected.filter((a) => a.assigned_rep_id && a.assigned_rep_id !== target).length;
  const save = async () => {
    setState('busy'); setError('');
    try {
      const done = await api.accounts.assignMany(selected.map((a) => a.id), target);
      onDone({ assigned_rep_id: done.assigned_rep_id, assigned_rep: done.assigned_rep });
    } catch (e) { setError(e instanceof Error && e.message ? e.message : tl('Not saved. Try again.', 'No se guardó. Intente de nuevo.')); setState('idle'); }
  };
  return <div role="region" aria-label={tl('Assign customers', 'Asignar clientes')} className="flex flex-wrap items-center gap-3 border-b border-line bg-accent-soft px-4 py-3 text-sm text-ink sm:px-7">
    <strong>{selected.length === 1 ? tl('1 customer selected', '1 cliente seleccionado') : tl(`${selected.length} customers selected`, `${selected.length} clientes seleccionados`)}</strong>
    {failed ? <span role="alert">{tl('Sales reps could not be loaded.', 'No se pudieron cargar los vendedores.')}</span>
      : reps?.length === 0 ? <span>{tl('First invite a Sales Rep in Settings → Team.', 'Primero invite a un vendedor en Configuración → Equipo.')}</span>
        : <><select aria-label={tl('Give them to', 'Asignar a')} value={rep} disabled={!reps || state === 'busy'} onChange={(e) => setRep(e.target.value)} className="min-h-11 rounded-lg border border-line-strong bg-white px-3">
          <option value="">{tl('Give them to…', 'Asignar a…')}</option>
          {(reps ?? []).map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
          <option value="none">{tl('No rep', 'Sin vendedor')}</option></select>
        {state === 'confirm' ? <><span role="alert" className="font-semibold text-[#912018]">{tl(`${moving} of them already belong to another rep, who will stop seeing them.`, `${moving} de ellos ya son de otro vendedor, que dejará de verlos.`)}</span>
          <button type="button" onClick={() => void save()} className="min-h-11 rounded-lg bg-[#b42318] px-4 font-semibold text-white">{tl('Yes, move them', 'Sí, moverlos')}</button></>
          : <button type="button" disabled={!rep || state === 'busy'} onClick={() => (moving ? setState('confirm') : void save())} className="min-h-11 rounded-lg bg-accent px-4 font-semibold text-white disabled:opacity-50">{state === 'busy' ? tl('Saving…', 'Guardando…') : tl('Assign', 'Asignar')}</button>}</>}
    <button type="button" disabled={state === 'busy'} onClick={onClear} className="min-h-11 px-2 font-semibold text-accent-strong">{tl('Clear', 'Quitar selección')}</button>
    {error && <p role="alert" className="w-full text-[#912018]">{error}</p>}
  </div>;
}

export function Accounts() {
  useT();
  const { role } = useAuth();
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
  const [repsKnown, setRepsKnown]         = useState(false);
  const [picked, setPicked]               = useState<ReadonlySet<string>>(new Set());
  const [repFilter, setRepFilter]         = useState('');
  const [notice, setNotice]               = useState('');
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
          setRepsKnown(r.reps_known === true);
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
    const matchRep = !repFilter || (repFilter === 'none' ? !a.assigned_rep_id : a.assigned_rep_id === repFilter);
    return matchFilter && matchSearch && matchRep;
  });

  // Only a fresh list with known reps may be changed, so nobody is moved by mistake.
  const canAssign = (role === 'owner' || role === 'manager') && repsKnown;
  // Rows a search has hidden are never changed: what is assigned is what is on the screen.
  const selected = filtered.filter((a) => picked.has(a.id));
  const allPicked = filtered.length > 0 && selected.length === filtered.length;
  const repOptions = [...new Map(accounts.filter((a) => a.assigned_rep_id).map((a) => [a.assigned_rep_id!, a.assigned_rep ?? 'Rep']))].sort((a, b) => a[1].localeCompare(b[1]));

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
          {canAssign && <select aria-label={tl('Filter by rep', 'Filtrar por vendedor')} value={repFilter} onChange={(e) => setRepFilter(e.target.value)} className="rounded-lg border border-line bg-white px-2 text-xs font-medium text-muted">
            <option value="">{tl('Every rep', 'Todos los vendedores')}</option><option value="none">{tl('No rep yet', 'Sin vendedor')}</option>
            {repOptions.map(([id, name]) => <option key={id} value={id}>{name}</option>)}</select>}
        </div>
        {canAssign && !selected.length && !notice && accounts.length > 0 && <p className="text-sm text-muted">{tl('Tick customers to give them to a sales rep, many at once.', 'Marque clientes para asignarlos a un vendedor, varios a la vez.')}</p>}
        {notice && <p role="status" className="text-sm font-semibold text-[#067647]">{notice}</p>}
      </div>
      {canAssign && selected.length > 0 && <AssignBar selected={selected} onClear={() => setPicked(new Set())} onDone={(rep) => {
        const ids = new Set(selected.map((a) => a.id));
        const next = accounts.map((a) => (ids.has(a.id) ? { ...a, ...rep } : a));
        setAccounts(next);
        writeViewCache('accounts:list', { accounts: next, total: total ?? next.length });
        setSelected((open) => (open && ids.has(open.id) ? { ...open, ...rep } : open));
        setPicked(new Set());
        setNotice(rep.assigned_rep ? tl(`${ids.size} given to ${rep.assigned_rep}.`, `${ids.size} asignados a ${rep.assigned_rep}.`) : tl(`${ids.size} left without a rep.`, `${ids.size} quedaron sin vendedor.`));
      }} />}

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
                {canAssign && <th className="w-12 pl-4"><label className="flex h-11 w-11 cursor-pointer items-center justify-center"><input type="checkbox" className="h-5 w-5" checked={allPicked}
                  aria-label={tl(`Select all ${filtered.length} shown`, `Seleccionar los ${filtered.length} que se muestran`)}
                  onChange={() => { setNotice(''); setPicked(allPicked ? new Set() : new Set(filtered.map((a) => a.id))); }} /></label></th>}
                {[tl('Account', 'Cliente'), tl('Health', 'Estado'), tl('Balance', 'Saldo'), tl('Avg Order', 'Pedido promedio'), tl('Last Order', 'Último pedido'), tl('Rep', 'Vendedor')].map((h) => (
                  <th key={h} className="px-5 py-3 text-left text-xs font-semibold text-slate-400 uppercase tracking-wider">
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-50">
              {filtered.map((a) => <AccountRow key={a.id} account={a} onClick={() => setSelected(a)} checked={picked.has(a.id)} onCheck={canAssign ? () => {
                setNotice('');
                setPicked((old) => { const next = new Set(old); if (!next.delete(a.id)) next.add(a.id); return next; });
              } : undefined} />)}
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
