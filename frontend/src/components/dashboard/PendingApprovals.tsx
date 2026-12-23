import React, { useEffect, useState } from 'react';
import { CheckCircle, XCircle, Mail, ShoppingCart, FileText, Loader2, ClipboardList, BellRing } from 'lucide-react';
import toast from 'react-hot-toast';
import { api, Draft, type ActionApprovalRequest, type RecentDelivery } from '../../lib/api';
import { approvalNotice, deliveryNotice } from '../../lib/approvalStatus';
import { draftTotal } from '../../lib/draftTotal';
import { verifiedPendingDrafts } from '../../lib/sourceEvidence';
import { Card, CardHeader } from '../ui/Card';
import { useAuth } from '../../hooks/useAuth';
import { formatCurrency, localeFor, tr, useT, type TranslationKey } from '../../lib/i18n';

const ACTION_META: Record<string, { label: TranslationKey; icon: React.ElementType; color: string }> = {
  draft_customer_email:    { label: 'approvals.type.email',  icon: Mail,          color: 'text-blue-600'   },
  draft_purchase_order:    { label: 'approvals.type.po',     icon: ShoppingCart,  color: 'text-emerald-600'},
  generate_external_report:{ label: 'approvals.type.report', icon: FileText,      color: 'text-purple-600' },
  // Draft types that are emailed after approval.
  email_reply:               { label: 'approvals.type.email',    icon: Mail,         color: 'text-blue-600'   },
  purchase_order:            { label: 'approvals.type.po',       icon: ShoppingCart, color: 'text-emerald-600'},
  draft_collection_reminder: { label: 'approvals.type.reminder', icon: BellRing,     color: 'text-amber-600'  },
};

const EMAILED_TYPES = new Set(['email_reply', 'purchase_order', 'draft_collection_reminder']);
const ONE_ADDRESS = /^[^@,;<>\s]{1,64}@[^@,;<>\s]+\.[^@,;<>\s]+$/;

function recipientOf(content: Record<string, unknown>): string {
  const to = typeof content.to === 'string' && content.to.trim() ? content.to : content.to_email;
  return typeof to === 'string' ? to.trim() : '';
}

function DraftPreview({ draft }: { draft: Draft }) {
  const { t, lang } = useT();
  const c = draft.content;
  if (EMAILED_TYPES.has(draft.action_type)) {
    return (
      <div className="text-xs text-slate-600 bg-slate-50 rounded-lg p-2.5 space-y-0.5 mt-2">
        <div><span className="text-slate-400">{t('approvals.to')}</span> {recipientOf(c) || '—'}</div>
        <div><span className="text-slate-400">{t('approvals.subject')}</span> {String(c.subject ?? '')}</div>
        <div className="line-clamp-2 text-slate-500 mt-1 whitespace-pre-line">{String(c.body ?? '')}</div>
      </div>
    );
  }
  if (draft.action_type === 'draft_customer_email') {
    return (
      <div className="text-xs text-slate-600 bg-slate-50 rounded-lg p-2.5 space-y-0.5 mt-2">
        <div><span className="text-slate-400">{t('approvals.to')}</span> {String(c.to ?? '')}</div>
        <div><span className="text-slate-400">{t('approvals.subject')}</span> {String(c.subject ?? '')}</div>
        <div className="line-clamp-2 text-slate-500 mt-1">{String(c.body ?? '')}</div>
      </div>
    );
  }
  if (draft.action_type === 'draft_purchase_order') {
    const total = draftTotal(c);
    return (
      <div className="text-xs text-slate-600 bg-slate-50 rounded-lg p-2.5 space-y-0.5 mt-2">
        <div><span className="text-slate-400">{t('approvals.vendor')}</span> {String(c.vendor_name || t('approvals.notKnown'))}</div>
        <div><span className="text-slate-400">{t('approvals.total')}</span> <span className="font-medium">{total === null ? t('approvals.notKnown') : formatCurrency(lang, total)}</span></div>
      </div>
    );
  }
  return null;
}

function DraftCard({ draft, onRemove, canApprove, onApproved }: {
  draft: Draft; onRemove: (id: string) => void; canApprove: boolean; onApproved?: () => void;
}) {
  const { t, lang } = useT();
  const [busy, setBusy] = useState<'approve' | 'reject' | null>(null);
  const known = ACTION_META[draft.action_type];
  const meta = known
    ? { ...known, label: t(known.label) }
    : { label: draft.action_type, icon: FileText, color: 'text-slate-600' };
  const Icon = meta.icon;

  const approve = async () => {
    if (!window.confirm(tr('approvals.confirm'))) return;
    const content = draft.content;
    setBusy('approve');
    try {
      // The server is the judge of what an approval needs. It answers 422 with
      // a code when the recipient is missing or when the message holds
      // financial details that need explicit consent; ask, then try again.
      let request: ActionApprovalRequest = {};
      let result;
      for (let step = 0; step < 3 && !result; step += 1) {
        try {
          result = Object.keys(request).length > 0
            ? await api.actions.approve(draft.id, request)
            : await api.actions.approve(draft.id);
        } catch (err) {
          const code = (err as { code?: string }).code;
          if ((code === 'recipient_missing' || code === 'draft_incomplete') && !request.edited_content) {
            const fields = (err as { detail?: { fields?: unknown } }).detail?.fields;
            const missing = Array.isArray(fields) ? fields : [];
            const edited: Record<string, unknown> = { ...content };
            // An order drafted from a stock alert has no quantity until a person decides.
            if (missing.includes('qty')) {
              const answer = window.prompt(tr('approvals.askQuantity', { product: String(content.product_name ?? '') }))?.trim();
              if (!answer) return;
              if (!/^[1-9]\d{0,6}$/.test(answer)) { toast.error(tr('approvals.badQuantity')); return; }
              edited.qty = Number(answer);
            }
            // No recipient on file (e.g. a supplier or customer without an email).
            if (code === 'recipient_missing') {
              const answer = window.prompt(tr('approvals.askRecipient'))?.trim();
              if (!answer) return;
              if (!ONE_ADDRESS.test(answer)) { toast.error(tr('approvals.badRecipient')); return; }
              edited.to = answer;
            }
            if (code === 'draft_incomplete' && !missing.includes('qty')) throw err;
            request = { ...request, edited_content: edited };
          } else if (code === 'financial_consent_required' && !request.financial_disclosure_approved) {
            const detail = (err as { detail?: { recipient?: unknown } }).detail;
            const recipient = typeof detail?.recipient === 'string' && detail.recipient
              ? detail.recipient : recipientOf(content) || '—';
            // Cancel keeps the draft waiting; nothing is approved or sent.
            if (!window.confirm(tr('approvals.confirmMoney', { recipient }))) return;
            request = { ...request, financial_disclosure_approved: true };
          } else {
            throw err;
          }
        }
      }
      if (!result) return;
      const notice = approvalNotice(result);
      if (notice.severity === 'success') toast.success(notice.message);
      else toast(notice.message);
      onRemove(draft.id);
      onApproved?.();
    } catch (err) {
      const message = err instanceof Error && err.message ? err.message : '';
      toast.error(message ? `${tr('approvals.approveFailed')}: ${message}` : tr('approvals.approveFailed'));
    }
    finally   { setBusy(null); }
  };

  const reject = async () => {
    setBusy('reject');
    try {
      await api.actions.reject(draft.id);
      onRemove(draft.id);
    } catch { toast.error(tr('approvals.rejectFailed')); }
    finally   { setBusy(null); }
  };

  return (
    <div className="px-4 py-3 border-l-4 border-l-amber-400 bg-amber-50/40">
      <div className="flex items-center gap-2 mb-1">
        <Icon size={13} className={meta.color} />
        <span className="text-xs font-semibold text-slate-700">{meta.label}</span>
        <span className="ml-auto text-xs text-slate-400">
          {new Date(draft.created_at).toLocaleTimeString(localeFor(lang), { hour: '2-digit', minute: '2-digit' })}
        </span>
      </div>
      <DraftPreview draft={draft} />
      {canApprove && (
        <div className="flex gap-2 mt-2.5">
          <button
            onClick={approve}
            disabled={!!busy}
            className="flex items-center gap-1 px-2.5 py-1 text-xs font-medium text-white bg-emerald-600 hover:bg-emerald-700 rounded-lg transition-colors disabled:opacity-50"
          >
            {busy === 'approve' ? <Loader2 size={11} className="animate-spin" /> : <CheckCircle size={11} />}
            {t('approvals.approve')}
          </button>
          <button
            onClick={reject}
            disabled={!!busy}
            className="flex items-center gap-1 px-2.5 py-1 text-xs font-medium text-slate-600 bg-white border border-slate-200 hover:bg-slate-50 rounded-lg transition-colors disabled:opacity-50"
          >
            {busy === 'reject' ? <Loader2 size={11} className="animate-spin" /> : <XCircle size={11} />}
            {t('approvals.reject')}
          </button>
        </div>
      )}
    </div>
  );
}

const TONE_CLASS = {
  success: 'bg-emerald-50 text-emerald-700',
  pending: 'bg-amber-50 text-amber-700',
  problem: 'bg-red-50 text-red-700',
} as const;

/** Approved drafts and whether each email was sent (queued, sent, failed with a reason). */
export function RecentDeliveries({ refreshKey = 0 }: { refreshKey?: number }) {
  const { t } = useT();
  const [items, setItems] = useState<RecentDelivery[] | null>(null);
  const [paused, setPaused] = useState(false);
  const [error, setError] = useState(false);

  useEffect(() => {
    let alive = true;
    const load = () => {
      Promise.resolve()
        .then(() => api.actions.recent())
        .then((r) => {
          if (!alive) return;
          if (!r || !Array.isArray(r.items)) throw new Error('incomplete');
          setItems(r.items);
          setPaused(r.automation_paused === true);
          setError(false);
        })
        .catch(() => { if (alive) { setItems(null); setError(true); } });
    };
    load();
    const timer = setInterval(load, 30_000);
    return () => { alive = false; clearInterval(timer); };
  }, [refreshKey]);

  if (error) {
    return <p className="px-5 py-3 text-xs text-slate-500" role="status">{t('delivery.unavailable')}</p>;
  }
  if (!items || items.length === 0) return null;
  return (
    <section className="border-t border-slate-100" aria-label={t('delivery.title')}>
      <h3 className="px-5 pt-3 text-xs font-semibold uppercase tracking-wide text-slate-500">{t('delivery.title')}</h3>
      {paused && <p className="px-5 pt-1 text-xs text-amber-700" role="status">{t('delivery.paused')}</p>}
      <ul className="divide-y divide-slate-100">
        {items.map((item) => {
          const notice = deliveryNotice(item);
          return (
            <li key={item.draft_id} className="px-5 py-2 text-xs" data-testid="recent-delivery">
              <div className="flex items-center gap-2">
                <span className="truncate text-slate-700">{item.subject || item.recipient}</span>
                <span className={`ml-auto shrink-0 rounded-full px-2 py-0.5 font-medium ${TONE_CLASS[notice.tone]}`}>
                  {notice.label}
                </span>
              </div>
              <div className="text-slate-400 truncate">{item.recipient}</div>
              {notice.reason && <div className="text-slate-600 mt-0.5">{notice.reason}</div>}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

export function PendingApprovals() {
  const { t } = useT();
  const [drafts,  setDrafts]  = useState<Draft[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(false);
  const { canApprove } = useAuth();

  const fetch = () => {
    api.actions.pending()
      .then((r) => {
        const verified = verifiedPendingDrafts(r);
        if (!verified) throw new Error('Pending approvals response is incomplete');
        setDrafts(verified);
        setError(false);
      })
      .catch(() => { setDrafts([]); setError(true); })
      .finally(() => setLoading(false));
  };

  useEffect(() => {
    if (!canApprove) {
      setDrafts([]);
      setLoading(false);
      return;
    }
    fetch();
    const timer = setInterval(fetch, 30_000);
    return () => clearInterval(timer);
  }, [canApprove]);

  const remove = (id: string) => setDrafts((p) => p.filter((d) => d.id !== id));
  const [approvedCount, setApprovedCount] = useState(0);

  return (
    <Card>
      <CardHeader title={t('dash.pendingApprovals')} count={canApprove ? drafts.length || undefined : undefined} />
      {!canApprove ? (
        <p className="px-5 py-4 text-sm text-slate-600" role="status">
          {t('approvals.restricted')}
        </p>
      ) : loading ? (
        <div className="flex items-center gap-2 px-5 py-4 text-xs text-slate-400">
          <Loader2 size={13} className="animate-spin" /> {t('common.loading')}
        </div>
      ) : error ? (
        <p className="px-5 py-4 text-sm text-amber-800 bg-amber-50" role="alert">
          {t('approvals.unavailable')}
        </p>
      ) : drafts.length === 0 ? (
        <div className="flex items-center gap-2 px-5 py-4 text-sm text-slate-400">
          <ClipboardList size={15} className="opacity-50" />
          {t('approvals.empty')}
        </div>
      ) : (
        <div className="divide-y divide-slate-100">
          {drafts.map((d) => (
            <DraftCard key={d.id} draft={d} onRemove={remove} canApprove={canApprove}
              onApproved={() => setApprovedCount((n) => n + 1)} />
          ))}
        </div>
      )}
      {canApprove && <RecentDeliveries refreshKey={approvedCount} />}
    </Card>
  );
}
