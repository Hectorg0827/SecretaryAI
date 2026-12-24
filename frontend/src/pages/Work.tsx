import { useEffect, useState } from 'react';
import {
  CheckCircle2, Circle, Clock, Calendar,
  ShoppingCart, Mail, FileText, AlertTriangle,
  Check, X, RefreshCw, Briefcase
} from 'lucide-react';
import toast from 'react-hot-toast';
import { api } from '../lib/api';
import { isQuickBooksNotConnected } from '../lib/quickbooks';
import { approveWithNotice, recipientOf } from '../lib/approveDraft';
import { isOverdue, isThisWeek, isToday } from '../lib/calendarDay';
import { draftTotal } from '../lib/draftTotal';
import { currentLang, formatCurrency, formatDate, tl, tr, useT } from '../lib/i18n';
import { useAuth } from '../hooks/useAuth';

// ── Types ─────────────────────────────────────────────────────────────────────
type WorkItemType = 'approval' | 'follow_up' | 'inventory';

interface WorkItem {
  id:          string;
  type:        WorkItemType;
  title:       string;
  subtitle:    string;
  due_date?:   string;
  priority:    'high' | 'medium' | 'low';
  done:        boolean;
  queued?:     boolean;
  payload?:    Record<string, unknown>;
}

const TYPE_CONFIG: Record<WorkItemType, { Icon: React.ElementType; color: string; bg: string }> = {
  approval:   { Icon: CheckCircle2,  color: 'text-emerald-600', bg: 'bg-emerald-50' },
  follow_up:  { Icon: Calendar,      color: 'text-blue-600',    bg: 'bg-blue-50'    },
  inventory:  { Icon: ShoppingCart,  color: 'text-amber-600',   bg: 'bg-amber-50'   },
};

const ACTION_ICON: Record<string, React.ElementType> = {
  draft_customer_email:   Mail,
  draft_purchase_order:   ShoppingCart,
  generate_external_report: FileText,
};

const daysLabel = (date: string) => formatDate(currentLang(), date, { month: 'short', day: 'numeric' });

// ── Work item card ────────────────────────────────────────────────────────────
function WorkCard({
  item,
  onApprove,
  onReject,
  onDone,
  allowDraftPO = false,
}: {
  item: WorkItem;
  onApprove?: (id: string) => void;
  onReject?:  (id: string) => void;
  onDone?:    (id: string) => void;
  allowDraftPO?: boolean;
}) {
  const cfg = TYPE_CONFIG[item.type];
  const { Icon } = cfg;
  const ActionIcon = item.payload?.action_type
    ? (ACTION_ICON[String(item.payload.action_type)] ?? FileText)
    : Icon;

  const overdue = isOverdue(item.due_date) && !item.done;
  const canComplete = item.type !== 'inventory' || allowDraftPO;

  return (
    <div
      className={`flex items-start gap-3 p-4 rounded-xl border transition-all
        ${item.done
          ? 'opacity-40 bg-slate-50 border-slate-100'
          : 'bg-white border-slate-200 hover:border-slate-300 shadow-sm'
        }`}
    >
      {/* Done toggle */}
      {item.type === 'approval' ? (
        <span className="mt-0.5 text-xs text-amber-700" aria-label={tl('Requires an explicit approval decision', 'Necesita su decisión')}>
          <Circle className="w-5 h-5" />
        </span>
      ) : (
        <button
          type="button"
          aria-label={item.type === 'inventory' ? tl(`Create purchase order draft for ${item.title}`, `Crear borrador de orden de compra para ${item.title}`) : tl(`Complete ${item.title}`, `Completar ${item.title}`)}
          onClick={() => !item.done && !item.queued && onDone?.(item.id)}
          disabled={item.done || item.queued || !canComplete}
          className={`mt-0.5 flex-shrink-0 w-5 h-5 rounded-full border-2 flex items-center justify-center transition-colors
            ${item.done ? 'bg-emerald-500 border-emerald-500' : 'border-slate-300 hover:border-emerald-400'} disabled:cursor-default`}
        >
          {item.done && <Check className="w-3 h-3 text-white" />}
        </button>
      )}

      {/* Icon */}
      <div className={`flex-shrink-0 w-8 h-8 rounded-lg flex items-center justify-center ${cfg.bg}`}>
        <ActionIcon className={`w-4 h-4 ${cfg.color}`} />
      </div>

      {/* Content */}
      <div className="flex-1 min-w-0">
        <p className={`text-sm font-medium ${item.done ? 'line-through text-slate-400' : 'text-slate-800'}`}>
          {item.title}
        </p>
        <p className="text-xs text-slate-500 mt-0.5 truncate">{item.subtitle}</p>
        {item.queued && <p className="mt-1 text-xs font-medium text-amber-800" role="status">{tl('PO draft queued for approval; inventory is not resolved.', 'Borrador de orden en espera de aprobación; las existencias siguen bajas.')}</p>}
        {item.due_date && (
          <p className={`flex items-center gap-1 text-xs mt-1.5 font-medium
            ${overdue ? 'text-red-600' : 'text-slate-400'}`}
          >
            <Clock className="w-3 h-3" />
            {overdue ? tl('Overdue · ', 'Atrasado · ') : ''}{daysLabel(item.due_date)}
          </p>
        )}
      </div>

      {/* Action buttons (approvals only) */}
      {item.type === 'approval' && !item.done && (
        <div className="flex gap-1.5 flex-shrink-0">
          <button
            onClick={() => onApprove?.(item.id)}
            className="px-3 py-1.5 rounded-lg text-xs font-medium bg-emerald-600 text-white hover:bg-emerald-700 transition-colors flex items-center gap-1"
          >
            <Check className="w-3 h-3" /> {tl('Approve', 'Aprobar')}
          </button>
          <button
            onClick={() => onReject?.(item.id)}
            aria-label={tl('Reject', 'Rechazar')}
            className="px-2.5 py-1.5 rounded-lg text-xs font-medium bg-slate-100 text-slate-600 hover:bg-red-50 hover:text-red-600 transition-colors"
          >
            <X className="w-3 h-3" />
          </button>
        </div>
      )}
    </div>
  );
}

// ── Section header ────────────────────────────────────────────────────────────
function Section({ label, count, children }: { label: string; count: number; children: React.ReactNode }) {
  if (count === 0) return null;
  return (
    <div>
      <div className="flex items-center gap-2 mb-3">
        <h2 className="text-xs font-semibold text-slate-500 uppercase tracking-wider">{label}</h2>
        <span className="px-1.5 py-0.5 rounded text-xs font-bold bg-slate-100 text-slate-500">{count}</span>
      </div>
      <div className="space-y-2">{children}</div>
    </div>
  );
}

// ── Main page ─────────────────────────────────────────────────────────────────
export default function Work() {
  const { lang } = useT();
  const { canApprove, canAccessInventory, canDraftPO, role } = useAuth();
  const [items, setItems]   = useState<WorkItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [sourceErrors, setSourceErrors] = useState<string[]>([]);

  const load = async (silent = false) => {
    if (!silent) setLoading(true);
    else setRefreshing(true);

    const next: WorkItem[] = [];
    const failures: string[] = [];

    // ── Pending approvals
    if (canApprove) {
      try {
        const res = await api.get<{ drafts: { id: string; action_type: string; content: Record<string, unknown>; created_at: string }[] }>(
          '/api/actions/pending'
        );
        for (const d of res.drafts ?? []) {
          const c = d.content ?? {};
          let title = tl(d.action_type.replace(/_/g, ' ').replace(/\b\w/g, (l) => l.toUpperCase()), 'Borrador por aprobar');
          let subtitle = '';
          const vendor = c.vendor_name || c.product_name;
          const total = draftTotal(c);
          const to = recipientOf(c) || String(c.customer_name ?? '');
          if (d.action_type.includes('email') || d.action_type === 'draft_collection_reminder') {
            title    = d.action_type === 'draft_collection_reminder'
              ? tl(`Payment reminder to ${to || 'a customer'}`, `Recordatorio de pago a ${to || 'un cliente'}`)
              : tl(`Email draft to ${to || 'a recipient you choose'}`, `Borrador de correo para ${to || 'un destinatario por elegir'}`);
            subtitle = String(c.subject ?? '');
          } else if (d.action_type.includes('purchase_order')) {
            title    = tl(`PO draft — ${vendor || 'vendor not known yet'}`, `Borrador de orden — ${vendor || 'proveedor por confirmar'}`);
            subtitle = total === null ? tl('Total not known yet', 'Total aún sin calcular') : formatCurrency(currentLang(), total);
          }
          next.push({
            id:       `approval:${d.id}`,
            type:     'approval',
            title,
            subtitle,
            priority: 'high',
            done:     false,
            payload:  { draft_id: d.id, action_type: d.action_type, content: c },
          });
        }
      } catch { failures.push(tl('Approvals', 'Aprobaciones')); }
    }

    // ── Follow-up notes (pending, with due dates)
    if (role === 'owner' || role === 'manager') try {
      const res = await api.get<{ notes: { id: string; text: string; account_name?: string; due_date?: string; done: boolean }[] }>(
        '/api/dashboard/notes'
      );
      for (const n of (res.notes ?? []).filter((n) => !n.done)) {
        next.push({
          id:       `followup:${n.id}`,
          type:     'follow_up',
          title:    n.text,
          subtitle: n.account_name ? tl(`Account: ${n.account_name}`, `Cliente: ${n.account_name}`) : tl('Follow-up', 'Seguimiento'),
          due_date: n.due_date,
          priority: isOverdue(n.due_date) ? 'high' : isToday(n.due_date) ? 'medium' : 'low',
          done:     false,
          payload:  { note_id: n.id },
        });
      }
    } catch { failures.push(tl('Follow-up notes', 'Notas de seguimiento')); }

    // ── Critical inventory (auto-suggestions)
    if (canAccessInventory) try {
      const res = await api.get<{ alerts: { item_id: string; product_name: string; stock_status: string; needs_po: boolean }[] }>(
        '/api/inventory/alerts'
      );
      for (const item of (res.alerts ?? []).filter((i) => i.needs_po)) {
        next.push({
          id:       `inventory:${item.item_id}`,
          type:     'inventory',
          title:    tl(`Draft PO — ${item.product_name}`, `Crear orden — ${item.product_name}`),
          subtitle: `${item.stock_status === 'out_of_stock' ? tl('Out of stock', 'Agotado') : item.stock_status === 'critical' ? tl('Critical', 'Crítico') : tl('Low', 'Bajo')} — ${tl('reorder needed', 'hay que pedir')}`,
          priority: item.stock_status === 'out_of_stock' ? 'high' : 'medium',
          done:     false,
          payload:  { item_id: item.item_id, product_name: item.product_name },
        });
      }
    } catch (error) {
      // Not connected yet means nothing to suggest, not a failed read.
      if (!isQuickBooksNotConnected(error)) failures.push(tl('Inventory', 'Inventario'));
    }

    // Sort: overdue → today → high priority
    next.sort((a, b) => {
      const aOver = isOverdue(a.due_date) ? 0 : isToday(a.due_date) ? 1 : 2;
      const bOver = isOverdue(b.due_date) ? 0 : isToday(b.due_date) ? 1 : 2;
      if (aOver !== bOver) return aOver - bOver;
      const pw = { high: 0, medium: 1, low: 2 };
      return pw[a.priority] - pw[b.priority];
    });

    setItems(next);
    setSourceErrors(failures);
    setLoading(false);
    setRefreshing(false);
  };

  // Titles are written in the chosen language, so read again when it changes.
  useEffect(() => { load(); }, [lang]);

  const handleApprove = async (itemId: string) => {
    const item = items.find((i) => i.id === itemId);
    const draftId = item?.payload?.draft_id;
    if (typeof draftId !== 'string') return;
    if (!window.confirm(tr('approvals.confirm'))) return;
    const content = (item?.payload?.content ?? {}) as Record<string, unknown>;
    if (await approveWithNotice(draftId, content) === null) return;
    setItems((prev) => prev.map((i) => i.id === itemId ? { ...i, done: true } : i));
  };

  const handleReject = async (itemId: string) => {
    const item = items.find((i) => i.id === itemId);
    const draftId = item?.payload?.draft_id;
    if (typeof draftId !== 'string') return;
    try {
      await api.post(`/api/actions/reject/${draftId}`, { reason: 'Rejected from work queue' });
      setItems((prev) => prev.map((i) => i.id === itemId ? { ...i, done: true } : i));
      toast.success(tl('Rejected', 'Rechazado'));
    } catch {
      toast.error(tl('Rejection failed', 'No se pudo rechazar'));
    }
  };

  const handleDone = async (itemId: string) => {
    const item = items.find((i) => i.id === itemId);
    if (!item) return;

    if (item.type === 'follow_up' && item.payload?.note_id) {
      try {
        await api.patch(`/api/dashboard/notes/${item.payload.note_id}`, { done: true });
        setItems((prev) => prev.map((i) => i.id === itemId ? { ...i, done: true } : i));
      } catch { toast.error(tl('Follow-up could not be completed; no change was recorded.', 'No se pudo completar el seguimiento; no se registró ningún cambio.')); }
      return;
    }
    if (item.type === 'inventory' && item.payload?.item_id) {
      try {
        const result = await api.post<{ status: string; draft_id: string }>('/api/actions/draft-po', {
          item_id:      item.payload.item_id,
          product_name: item.payload.product_name,
        });
        if (result.status !== 'queued' || !result.draft_id) throw new Error('Draft queue confirmation missing');
        setItems((prev) => prev.map((i) => i.id === itemId ? { ...i, queued: true } : i));
        toast.success(tl('PO draft queued for approval; no order was sent.', 'Borrador de orden en espera de aprobación; no se envió ninguna orden.'));
      } catch {
        toast.error(tl('PO draft was not confirmed; please verify before retrying.', 'No se confirmó el borrador; revise antes de intentar de nuevo.'));
      }
      return;
    }
  };

  const pending = items.filter((i) => !i.done);
  const done    = items.filter((i) =>  i.done);

  const overdue   = pending.filter((i) => isOverdue(i.due_date));
  const today     = pending.filter((i) => !isOverdue(i.due_date) && isToday(i.due_date));
  const thisWeek  = pending.filter((i) => !isOverdue(i.due_date) && !isToday(i.due_date) && isThisWeek(i.due_date));
  const later     = pending.filter((i) => !isOverdue(i.due_date) && !isToday(i.due_date) && !isThisWeek(i.due_date));

  const totalPending = pending.length;
  const totalDone    = done.length;
  const pct = totalPending + totalDone > 0
    ? Math.round((totalDone / (totalPending + totalDone)) * 100)
    : 0;

  return (
    <div className="flex flex-col h-full bg-slate-50">
      {/* Header */}
      <div className="bg-white border-b border-slate-200 px-6 py-5">
        <div className="flex items-center justify-between mb-4">
          <div className="flex items-center gap-2">
            <Briefcase className="w-5 h-5 text-slate-700" />
            <h1 className="text-lg font-semibold text-slate-900">{tl('Work Queue', 'Pendientes')}</h1>
            {totalPending > 0 && (
              <span className="px-2 py-0.5 rounded-full text-xs font-bold bg-slate-900 text-white">
                {totalPending}
              </span>
            )}
          </div>
          <button
            onClick={() => load(true)}
            aria-label={tl('Refresh', 'Actualizar')}
            disabled={refreshing}
            className="p-2 rounded-lg hover:bg-slate-100 text-slate-400 transition-colors"
          >
            <RefreshCw className={`w-4 h-4 ${refreshing ? 'animate-spin' : ''}`} />
          </button>
        </div>

        {/* Progress bar */}
        {totalPending + totalDone > 0 && (
          <div>
            <div className="flex justify-between text-xs text-slate-500 mb-1.5">
              <span>{tl(`${totalDone} of ${totalPending + totalDone} done`, `${totalDone} de ${totalPending + totalDone} listos`)}</span>
              <span>{pct}%</span>
            </div>
            <div className="h-1.5 bg-slate-100 rounded-full overflow-hidden">
              <div
                className="h-full bg-emerald-500 rounded-full transition-all duration-500"
                style={{ width: `${pct}%` }}
              />
            </div>
          </div>
        )}
      </div>

      {/* Content */}
      <div className="flex-1 overflow-y-auto px-6 py-5 space-y-6 max-w-2xl mx-auto w-full">
        {!loading && sourceErrors.length > 0 && (
          <div role="alert" className="rounded-xl border border-amber-300 bg-amber-50 p-4 text-sm text-amber-900">
            <AlertTriangle className="w-4 h-4 inline mr-1" />
            {tl(`Work data is incomplete. Unavailable sources: ${sourceErrors.join(', ')}. Do not treat this as an all-clear.`,
              `Faltan datos. No se pudo leer: ${sourceErrors.join(', ')}. No significa que todo esté al día.`)}
          </div>
        )}
        {loading ? (
          <div className="space-y-3">
            {[...Array(5)].map((_, i) => (
              <div key={i} className="h-16 bg-white rounded-xl border border-slate-200 animate-pulse" />
            ))}
          </div>
        ) : totalPending === 0 && totalDone === 0 && sourceErrors.length === 0 ? (
          <div className="flex flex-col items-center justify-center py-20 text-slate-400 gap-3">
            <div className="w-14 h-14 rounded-2xl bg-slate-100 border border-slate-200 flex items-center justify-center">
              <CheckCircle2 className="w-6 h-6 text-slate-300" />
            </div>
            <div className="text-center">
              <p className="text-sm font-medium text-slate-500">{tl('All clear', 'Todo al día')}</p>
              <p className="text-xs mt-1">{tl('No pending work items', 'No hay pendientes')}</p>
            </div>
          </div>
        ) : (
          <>
            <Section label={tl('⚠ Overdue', '⚠ Atrasado')} count={overdue.length}>
              {overdue.map((item) => (
                <WorkCard key={item.id} item={item} onApprove={handleApprove} onReject={handleReject} onDone={handleDone} allowDraftPO={canDraftPO} />
              ))}
            </Section>

            <Section label={tl('Today', 'Hoy')} count={today.length}>
              {today.map((item) => (
                <WorkCard key={item.id} item={item} onApprove={handleApprove} onReject={handleReject} onDone={handleDone} allowDraftPO={canDraftPO} />
              ))}
            </Section>

            <Section label={tl('This week', 'Esta semana')} count={thisWeek.length}>
              {thisWeek.map((item) => (
                <WorkCard key={item.id} item={item} onApprove={handleApprove} onReject={handleReject} onDone={handleDone} allowDraftPO={canDraftPO} />
              ))}
            </Section>

            <Section label={tl('Later', 'Más adelante')} count={later.length}>
              {later.map((item) => (
                <WorkCard key={item.id} item={item} onApprove={handleApprove} onReject={handleReject} onDone={handleDone} allowDraftPO={canDraftPO} />
              ))}
            </Section>

            {done.length > 0 && (
              <Section label={tl('Completed', 'Completados')} count={done.length}>
                {done.slice(0, 5).map((item) => (
                  <WorkCard key={item.id} item={item} onDone={handleDone} />
                ))}
              </Section>
            )}
          </>
        )}
      </div>
    </div>
  );
}
