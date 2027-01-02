import { useEffect, useState, type FormEvent } from 'react';
import toast from 'react-hot-toast';
import {
  X, TrendingUp, TrendingDown, AlertTriangle, Clock,
  Mail, StickyNote, DollarSign, Calendar, Building2,
} from 'lucide-react';
import { InlineAssistant } from '../layout/InlineAssistant';
import { useDig } from '../../lib/dig';
import { api, Account } from '../../lib/api';
import { communications } from '../../lib/communicationsApi';
import { useAuth } from '../../hooks/useAuth';
import { currentLang, localeFor, tl, useT } from '../../lib/i18n';

/** One invoice from GET /api/accounts/{id}/orders. */
export interface AccountOrder {
  id: string;
  invoice_date: string;
  due_date: string | null;
  total_amount: number;
  balance_due: number | null;
  status: string;
}

export interface AccountOrdersResponse {
  account_id: string;
  orders: AccountOrder[];
  count: number;
  total: number;
  truncated: boolean;
  history_window_days: number;
  unmatched_invoices: number;
}

type OrdersState =
  | { status: 'loading' }
  | { status: 'error'; message: string }
  | { status: 'ready'; data: AccountOrdersResponse };

// The account response says whether an average was observed; a missing
// average must not be shown as $0.
type AccountWithQuality = Account & { avg_order_value_observed?: boolean };

interface Props {
  account: Account | null;
  onClose: () => void;
  onRepChanged?: (rep: RepChange) => void;
}

const HEALTH_CONFIG = {
  healthy:  { color: 'text-emerald-600', bg: 'bg-emerald-50', border: 'border-emerald-200', Icon: TrendingUp,    label: ['Healthy', 'Saludable']  },
  slowing:  { color: 'text-amber-600',   bg: 'bg-amber-50',   border: 'border-amber-200',   Icon: TrendingDown,  label: ['Slowing', 'Bajando']  },
  at_risk:  { color: 'text-orange-600',  bg: 'bg-orange-50',  border: 'border-orange-200',  Icon: AlertTriangle, label: ['At Risk', 'En riesgo']  },
  dormant:  { color: 'text-red-600',     bg: 'bg-red-50',     border: 'border-red-200',     Icon: Clock,         label: ['Dormant', 'Inactivo']  },
  unknown:  { color: 'text-slate-500',   bg: 'bg-slate-50',   border: 'border-slate-200',   Icon: Building2,     label: ['Unknown', 'Sin datos']  },
};

type Tab = 'overview' | 'orders' | 'notes';

const fmt = (n?: number | null) =>
  n != null ? `$${n.toLocaleString(localeFor(currentLang()), { minimumFractionDigits: 0, maximumFractionDigits: 0 })}` : '—';

const fmtMoney = (n?: number | null) =>
  n != null ? `$${n.toLocaleString(localeFor(currentLang()), { minimumFractionDigits: 2, maximumFractionDigits: 2 })}` : '—';

/** Date-only strings (YYYY-MM-DD) are calendar days, not UTC midnight. */
function fmtDate(d?: string | null): string {
  if (!d) return '—';
  const dateOnly = /^(\d{4})-(\d{2})-(\d{2})$/.exec(d);
  const parsed = dateOnly
    ? new Date(Number(dateOnly[1]), Number(dateOnly[2]) - 1, Number(dateOnly[3]))
    : new Date(d);
  if (Number.isNaN(parsed.getTime())) return '—';
  return parsed.toLocaleDateString(localeFor(currentLang()), { month: 'short', day: 'numeric', year: 'numeric' });
}

function isOrdersResponse(data: unknown): data is AccountOrdersResponse {
  const body = data as Partial<AccountOrdersResponse> | null;
  return !!body && Array.isArray(body.orders) && typeof body.total === 'number'
    && typeof body.history_window_days === 'number';
}

/** Invoices for one account. A failed read is shown as an error, never as "no orders". */
export function AccountOrders({ accountId }: { accountId: string }) {
  const { open } = useDig();
  const canDig = useAuth().hasPermission('view_own_accounts');
  const [state, setState] = useState<OrdersState>({ status: 'loading' });
  const [reload, setReload] = useState(0);

  useEffect(() => {
    let current = true;
    setState({ status: 'loading' });
    api.get<AccountOrdersResponse>(`/api/accounts/${encodeURIComponent(accountId)}/orders`)
      .then((data) => {
        if (!isOrdersResponse(data)) throw new Error(tl('The order history response was incomplete.', 'El historial de pedidos llegó incompleto.'));
        if (current) setState({ status: 'ready', data });
      })
      .catch((err: unknown) => {
        if (!current) return;
        const message = err instanceof Error && err.message ? err.message : tl('The server did not answer.', 'El servidor no respondió.');
        setState({ status: 'error', message });
      });
    return () => { current = false; };
  }, [accountId, reload]);

  if (state.status === 'loading') {
    return (
      <div className="space-y-2" role="status" aria-label={tl('Loading orders', 'Cargando pedidos')}>
        {[...Array(4)].map((_, i) => (
          <div key={i} className="h-12 bg-slate-100 rounded-lg animate-pulse" />
        ))}
      </div>
    );
  }

  if (state.status === 'error') {
    return (
      <div role="alert" className="rounded-lg border border-red-200 bg-red-50 p-3 text-xs text-red-700 space-y-2">
        <p className="flex items-start gap-1.5">
          <AlertTriangle className="w-3.5 h-3.5 mt-0.5 flex-shrink-0" />
          <span>{tl('Orders could not be loaded', 'No se pudieron cargar los pedidos')}: {state.message}</span>
        </p>
        <button
          type="button"
          onClick={() => setReload((n) => n + 1)}
          className="font-medium text-red-700 underline hover:text-red-800"
        >
          {tl('Try again', 'Intentar de nuevo')}
        </button>
      </div>
    );
  }

  const { orders, total, truncated, history_window_days: days, unmatched_invoices: unmatched } = state.data;
  return (
    <div className="space-y-2">
      <p className="text-xs text-slate-500">
        {total === 0
          ? tl(`No invoices for this account in the last ${days} days.`, `Este cliente no tiene facturas en los últimos ${days} días.`)
          : truncated
            ? tl(`Showing the newest ${orders.length} of ${total} invoices from the last ${days} days.`, `Se muestran las ${orders.length} más recientes de ${total} facturas de los últimos ${days} días.`)
            : tl(`${total} invoice${total === 1 ? '' : 's'} from the last ${days} days.`, `${total} factura${total === 1 ? '' : 's'} de los últimos ${days} días.`)}
      </p>
      {unmatched > 0 && (
        <p className="rounded-lg border border-amber-200 bg-amber-50 p-2 text-xs text-amber-800">
          {tl(`${unmatched} invoice${unmatched === 1 ? ' has' : 's have'} no customer attached in QuickBooks, so this list may be missing some orders.`,
            `${unmatched} factura${unmatched === 1 ? ' no tiene' : 's no tienen'} cliente en QuickBooks, así que pueden faltar pedidos en esta lista.`)}
        </p>
      )}
      {orders.map((o) => (
        <button key={o.id} type="button" disabled={!canDig || !o.invoice_date || /^(void|cancel|delet|draft)/i.test(o.status ?? '')} aria-label={tl(`Open invoice of ${fmtDate(o.invoice_date)}, ${fmtMoney(o.total_amount)}`, `Abrir factura del ${fmtDate(o.invoice_date)}, ${fmtMoney(o.total_amount)}`)}
          onClick={() => o.invoice_date && open({ start: o.invoice_date, end: o.invoice_date, steps: [{ kind: 'account', key: accountId }, { kind: 'document', key: o.id }] })}
          className="flex w-full items-center justify-between rounded-lg border border-slate-100 p-3 text-left transition-colors enabled:hover:bg-slate-50">
          <div>
            <p className="text-xs font-medium text-slate-700">{tl('QuickBooks ref', 'Ref. de QuickBooks')} {o.id}</p>
            <p className="text-xs text-slate-400">{fmtDate(o.invoice_date)}</p>
          </div>
          <div className="text-right">
            <p className="text-xs font-semibold text-slate-800">{fmtMoney(o.total_amount)}</p>
            {o.status && <p className="text-xs text-slate-400 capitalize">{o.status === 'open' ? tl('open', 'abierta') : o.status === 'paid' ? tl('paid', 'pagada') : o.status}</p>}
            {o.status === 'open' && o.balance_due != null && (
              <p className="text-xs text-slate-500">{fmtMoney(o.balance_due)} {tl('still owed', 'por pagar')}</p>
            )}
          </div>
        </button>
      ))}
    </div>
  );
}

type Rep = { id: string; name: string };
type RepChange = { assigned_rep_id: string | null; assigned_rep: string | null };

/** Owners and managers decide which sales rep sees this customer. */
function RepPicker({ account, onChanged }: { account: Account; onChanged?: (rep: RepChange) => void }) {
  const [reps, setReps] = useState<Rep[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let current = true;
    api.get<{ reps: Rep[] }>('/api/accounts/reps/list')
      .then((r) => { if (current) setReps(Array.isArray(r.reps) ? r.reps : []); })
      .catch(() => { if (current) setFailed(true); });
    return () => { current = false; };
  }, []);

  const assign = async (repId: string) => {
    setSaving(true);
    try {
      await api.put(`/api/accounts/${encodeURIComponent(account.id)}/rep`, { rep_id: repId || null });
      const name = reps?.find((r) => r.id === repId)?.name ?? null;
      onChanged?.({ assigned_rep_id: repId || null, assigned_rep: name });
      toast.success(name ? tl(`${account.name} now belongs to ${name}.`, `${account.name} ahora es de ${name}.`)
        : tl(`${account.name} has no rep now.`, `${account.name} quedó sin vendedor.`));
    } catch (err) {
      toast.error(err instanceof Error && err.message ? err.message : tl('The rep could not be changed.', 'No se pudo cambiar el vendedor.'));
    } finally {
      setSaving(false);
    }
  };

  if (failed) return <p role="alert" className="text-xs text-amber-800">{tl('Sales reps could not be loaded.', 'No se pudieron cargar los vendedores.')}</p>;
  if (!reps) return null;
  if (reps.length === 0) {
    return <p className="text-xs text-slate-500">{tl('To give this customer to a rep, first invite a Sales Rep in Settings → Team.', 'Para asignar este cliente, primero invite a un vendedor en Configuración → Equipo.')}</p>;
  }
  return (
    <label className="block text-xs text-slate-500">
      {tl('Sales rep for this customer', 'Vendedor de este cliente')}
      <select disabled={saving} value={account.assigned_rep_id ?? ''} onChange={(e) => void assign(e.target.value)}
        className="mt-1 w-full px-3 py-2 border border-slate-200 rounded-lg bg-white text-slate-800">
        <option value="">{tl('No rep', 'Sin vendedor')}</option>
        {reps.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
      </select>
    </label>
  );
}

export function AccountDetail({ account, onClose, onRepChanged }: Props) {
  useT();
  const { canTriggerActions, role } = useAuth();
  const canAssignRep = role === 'owner' || role === 'manager';
  const [tab, setTab]         = useState<Tab>('overview');
  const [note, setNote]       = useState('');
  const [notes, setNotes]     = useState<{ id: string; text: string; created_at: string }[]>([]);
  const [savingNote, setSavingNote] = useState(false);
  const [draftingEmail, setDraftingEmail] = useState(false);
  const [notesFailed, setNotesFailed] = useState(false);
  const [emailOpen, setEmailOpen] = useState(false);
  const [emailTo, setEmailTo] = useState('');
  const [subject, setSubject] = useState('');
  const [purpose, setPurpose] = useState('');

  const accountId = account?.id;

  useEffect(() => {
    setTab('overview');
    setNotes([]);
    setNote('');
    setEmailOpen(false);
    setPurpose('');
    setSubject('');
    setEmailTo(account?.email ?? '');
  }, [accountId]);

  useEffect(() => {
    if (tab === 'notes' && account) {
      loadNotes();
    }
  }, [tab, accountId]);

  const loadNotes = async () => {
    if (!account) return;
    try {
      const res = await api.get<{ notes: { id: string; text: string; created_at: string }[] }>(
        `/api/dashboard/notes?account_name=${encodeURIComponent(account.name)}`
      );
      setNotes(res.notes ?? []);
      setNotesFailed(false);
    } catch {
      // A failed read is not the same as "no notes".
      setNotes([]);
      setNotesFailed(true);
    }
  };

  const saveNote = async () => {
    if (!note.trim() || !account) return;
    setSavingNote(true);
    try {
      await api.post('/api/dashboard/notes', { text: note.trim(), account_name: account.name });
      setNote('');
      loadNotes();
    } catch {
      toast.error(tl('The note could not be saved.', 'No se pudo guardar la nota.'));
    } finally {
      setSavingNote(false);
    }
  };

  // Lola writes it, it is saved as a real draft, and it waits for approval.
  const draftEmail = async (event: FormEvent) => {
    event.preventDefault();
    if (!account || !purpose.trim()) return;
    setDraftingEmail(true);
    try {
      await communications.draftNew({
        to: emailTo.trim(), subject: subject.trim(), language: currentLang(),
        purpose: `Customer: ${account.name}. ${purpose.trim()}`,
      });
      setEmailOpen(false);
      setPurpose('');
      setSubject('');
      toast.success(tl('Draft saved. Check it in the Inbox and approve it to send.', 'Borrador guardado. Revíselo en la Bandeja y apruébelo para enviarlo.'));
    } catch (err) {
      const reason = err instanceof Error && err.message ? `: ${err.message}` : '';
      toast.error(`${tl('The email could not be drafted', 'No se pudo redactar el correo')}${reason}`);
    } finally {
      setDraftingEmail(false);
    }
  };

  if (!account) return null;

  const health = HEALTH_CONFIG[account.health_status] ?? HEALTH_CONFIG.unknown;
  const { Icon: HealthIcon } = health;

  const avgOrderObserved = (account as AccountWithQuality).avg_order_value_observed !== false;

  return (
    <div className="flex flex-col h-full bg-white border-l border-slate-200 overflow-hidden">
      {/* Header */}
      <div className="flex items-start justify-between px-5 pt-5 pb-4 border-b border-slate-100">
        <div className="flex-1 min-w-0 mr-3">
          <div className="flex items-center gap-2 mb-1">
            <h2 className="text-base font-semibold text-slate-900 truncate">{account.name}</h2>
            <span className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-xs font-medium border ${health.bg} ${health.color} ${health.border}`}>
              <HealthIcon className="w-3 h-3" />
              {tl(health.label[0], health.label[1])}
            </span>
          </div>
          <div className="flex items-center gap-3 text-xs text-slate-500">
            {account.email && (
              <span className="flex items-center gap-1">
                <Mail className="w-3 h-3" />{account.email}
              </span>
            )}
            {account.state && (
              <span className="flex items-center gap-1">
                <Building2 className="w-3 h-3" />{account.state}
              </span>
            )}
          </div>
        </div>
        <button onClick={onClose} aria-label={tl('Close', 'Cerrar')} className="p-1.5 rounded-lg hover:bg-slate-100 text-slate-400 hover:text-slate-600 transition-colors">
          <X className="w-4 h-4" />
        </button>
      </div>

      {/* KPI strip */}
      <div className="grid grid-cols-3 divide-x divide-slate-100 border-b border-slate-100">
        {[
          { label: tl('Balance', 'Saldo'),    value: fmt(account.current_balance),  Icon: DollarSign },
          { label: tl('Avg Order', 'Pedido promedio'),  value: avgOrderObserved ? fmt(account.avg_order_value) : '—', Icon: TrendingUp },
          { label: tl('Last Order', 'Último pedido'), value: fmtDate(account.last_order_date), Icon: Calendar  },
        ].map(({ label, value, Icon }) => (
          <div key={label} className="px-4 py-3 text-center">
            <Icon className="w-3.5 h-3.5 text-slate-400 mx-auto mb-0.5" />
            <p className="text-sm font-semibold text-slate-800">{value}</p>
            <p className="text-xs text-slate-400">{label}</p>
          </div>
        ))}
      </div>

      {/* Quick actions */}
      {canTriggerActions && (
        <div className="flex gap-2 px-4 py-3 border-b border-slate-100">
          <button
            onClick={() => setEmailOpen((open) => !open)}
            aria-expanded={emailOpen}
            disabled={draftingEmail}
            className="flex-1 flex items-center justify-center gap-1.5 text-xs font-medium px-3 py-2 rounded-lg bg-blue-50 text-blue-700 hover:bg-blue-100 transition-colors disabled:opacity-50"
          >
            <Mail className="w-3.5 h-3.5" />
            {draftingEmail ? tl('Drafting…', 'Redactando…') : tl('Draft Email', 'Redactar correo')}
          </button>
          <button
            onClick={() => setTab('notes')}
            className="flex-1 flex items-center justify-center gap-1.5 text-xs font-medium px-3 py-2 rounded-lg bg-slate-50 text-slate-700 hover:bg-slate-100 transition-colors"
          >
            <StickyNote className="w-3.5 h-3.5" />
            {tl('Add Note', 'Agregar nota')}
          </button>
        </div>
      )}

      {canTriggerActions && emailOpen && (
        <form onSubmit={draftEmail} className="space-y-2 px-4 py-3 border-b border-slate-100 text-xs">
          <input aria-label={tl('To', 'Para')} type="email" required placeholder={tl('Customer email address', 'Correo del cliente')}
            value={emailTo} onChange={(e) => setEmailTo(e.target.value)} className="w-full px-3 py-2 border border-slate-200 rounded-lg" />
          <input aria-label={tl('Subject', 'Asunto')} required maxLength={300} placeholder={tl('Subject', 'Asunto')}
            value={subject} onChange={(e) => setSubject(e.target.value)} className="w-full px-3 py-2 border border-slate-200 rounded-lg" />
          <textarea aria-label={tl('What should the email say?', '¿Qué debe decir el correo?')} required rows={3} maxLength={2000}
            placeholder={tl('What should the email say?', '¿Qué debe decir el correo?')}
            value={purpose} onChange={(e) => setPurpose(e.target.value)} className="w-full px-3 py-2 border border-slate-200 rounded-lg resize-none" />
          <button type="submit" disabled={draftingEmail || !purpose.trim() || !subject.trim() || !emailTo.trim()}
            className="w-full font-medium px-3 py-2 rounded-lg bg-blue-600 text-white disabled:opacity-50">
            {draftingEmail ? tl('Drafting…', 'Redactando…') : tl('Write the draft', 'Redactar borrador')}
          </button>
          <p className="text-slate-500">{tl('It waits for approval. Nothing is sent now.', 'Queda en espera de aprobación. No se envía nada ahora.')}</p>
        </form>
      )}

      {/* Tabs */}
      <div className="flex border-b border-slate-100 px-4">
        {(['overview', 'orders', 'notes'] as Tab[]).map((t) => (
          <button
            key={t}
            onClick={() => setTab(t)}
            className={`px-3 py-2.5 text-xs font-medium capitalize border-b-2 -mb-px transition-colors ${
              tab === t
                ? 'border-blue-600 text-blue-700'
                : 'border-transparent text-slate-500 hover:text-slate-700'
            }`}
          >
            {t === 'overview' ? tl('Overview', 'Resumen') : t === 'orders' ? tl('Orders', 'Pedidos') : tl('Notes', 'Notas')}
          </button>
        ))}
      </div>

      {/* Tab content */}
      <div className="flex-1 overflow-y-auto">
        {/* Overview tab */}
        {tab === 'overview' && (
          <div className="p-4 space-y-4">
            {/* Health score bar */}
            {account.health_score != null && (
              <div>
                <div className="flex justify-between text-xs mb-1">
                  <span className="text-slate-500">{tl('Health score', 'Puntaje de salud')}</span>
                  <span className={`font-medium ${health.color}`}>{account.health_score}/100</span>
                </div>
                <div className="h-1.5 bg-slate-100 rounded-full overflow-hidden">
                  <div
                    className={`h-full rounded-full transition-all ${
                      account.health_score >= 75 ? 'bg-emerald-500' :
                      account.health_score >= 50 ? 'bg-amber-400' :
                      account.health_score >= 25 ? 'bg-orange-500' : 'bg-red-500'
                    }`}
                    style={{ width: `${account.health_score}%` }}
                  />
                </div>
              </div>
            )}

            {/* Details */}
            <div className="space-y-2">
              {[
                { label: tl('Phone', 'Teléfono'),        value: account.phone },
                { label: tl('Rep', 'Vendedor'),          value: account.assigned_rep },
                { label: tl('Outstanding', 'Por cobrar'),  value: fmt(account.current_balance) },
              ].filter((r) => r.value).map(({ label, value }) => (
                <div key={label} className="flex justify-between text-xs">
                  <span className="text-slate-400">{label}</span>
                  <span className="text-slate-700 font-medium">{value}</span>
                </div>
              ))}
            </div>
            {canAssignRep && <RepPicker key={account.id} account={account} onChanged={onRepChanged} />}
          </div>
        )}

        {/* Orders tab */}
        {tab === 'orders' && (
          <div className="p-4">
            <AccountOrders key={account.id} accountId={account.id} />
          </div>
        )}

        {/* Notes tab */}
        {tab === 'notes' && (
          <div className="p-4 space-y-3">
            {canTriggerActions && (
              <div className="space-y-2">
                <textarea
                  rows={3}
                  placeholder={tl('Add a note about this account...', 'Agregue una nota sobre este cliente...')}
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                  className="w-full text-xs px-3 py-2 border border-slate-200 rounded-lg resize-none outline-none focus:border-blue-400 focus:ring-1 focus:ring-blue-100"
                />
                <button
                  onClick={saveNote}
                  disabled={savingNote || !note.trim()}
                  className="w-full text-xs font-medium px-3 py-2 rounded-lg bg-blue-600 text-white hover:bg-blue-700 disabled:opacity-50 transition-colors"
                >
                  {savingNote ? tl('Saving…', 'Guardando…') : tl('Save Note', 'Guardar nota')}
                </button>
              </div>
            )}
            {notesFailed ? (
              <p role="alert" className="text-xs text-amber-800 text-center py-4">{tl('Notes could not be loaded.', 'No se pudieron cargar las notas.')}</p>
            ) : notes.length === 0 ? (
              <p className="text-xs text-slate-400 text-center py-4">{tl('No notes yet', 'Todavía no hay notas')}</p>
            ) : (
              <div className="space-y-2">
                {notes.map((n) => (
                  <div key={n.id} className="p-3 rounded-lg bg-amber-50 border border-amber-100">
                    <p className="text-xs text-slate-700">{n.text}</p>
                    <p className="text-xs text-slate-400 mt-1">{fmtDate(n.created_at)}</p>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>

      {/* Inline AI */}
      <div className="border-t border-slate-100">
        <InlineAssistant
          context={{
            type: 'account',
            label: account.name,
            data: {
              name:          account.name,
              health_status: account.health_status,
              health_score:  account.health_score,
              last_order:    account.last_order_date,
              balance:       account.current_balance,
              avg_order:     avgOrderObserved ? account.avg_order_value : null,
            },
          }}
          initialSuggestion={
            account.health_status === 'dormant'
              ? tl(`${account.name} has gone dormant. Want me to draft a re-engagement email?`, `${account.name} está inactivo. ¿Quiere que redacte un correo para reactivarlo?`)
              : account.health_status === 'at_risk'
              ? tl(`${account.name} is showing signs of slowing. Want me to flag this for follow-up?`, `${account.name} está comprando menos. ¿Quiere que lo marque para seguimiento?`)
              : undefined
          }
        />
      </div>
    </div>
  );
}
