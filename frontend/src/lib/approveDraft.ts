import toast from 'react-hot-toast';
import { api, type ActionApprovalRequest, type ActionApprovalResult } from './api';
import { approvalNotice } from './approvalStatus';
import { tr } from './i18n';

const ONE_ADDRESS = /^[^@,;<>\s]{1,64}@[^@,;<>\s]+\.[^@,;<>\s]+$/;
/** Quantity or recipient, money consent and new-address check, then the final try. */
const MAX_TRIES = 6;

/** The address a draft will be emailed to; one rule for every approval screen. */
export function recipientOf(content: Record<string, unknown>): string {
  const to = typeof content.to === 'string' && content.to.trim() ? content.to : content.to_email;
  return typeof to === 'string' ? to.trim() : '';
}

/**
 * Approve a draft, asking for whatever the server says is still needed.
 *
 * The server is the judge: it answers 422 with a code when details are missing,
 * when money amounts would go to an outside address, or when the address is
 * new. Returns null when the person cancels; the draft then stays pending.
 */
export async function approveDraft(
  id: string, content: Record<string, unknown>, first: ActionApprovalRequest = {},
): Promise<ActionApprovalResult | null> {
  let request = first;
  for (let attempt = 0; attempt < MAX_TRIES; attempt += 1) {
    try {
      return Object.keys(request).length > 0
        ? await api.actions.approve(id, request)
        : await api.actions.approve(id);
    } catch (err) {
      const { code, detail } = err as { code?: string; detail?: { fields?: unknown; recipient?: unknown } };
      const current = request.edited_content ?? content;
      const recipient = typeof detail?.recipient === 'string' && detail.recipient
        ? detail.recipient : recipientOf(current) || '—';
      if (code === 'recipient_missing' || code === 'draft_incomplete') {
        const missing = Array.isArray(detail?.fields) ? detail.fields : [];
        const edited: Record<string, unknown> = { ...current };
        let answered = false;
        // An order drafted from a stock alert has no quantity until a person decides.
        if (missing.includes('qty')) {
          const answer = window.prompt(tr('approvals.askQuantity', { product: String(current.product_name ?? '') }))?.trim();
          if (!answer) return null;
          if (!/^[1-9]\d{0,6}$/.test(answer)) { toast.error(tr('approvals.badQuantity')); return null; }
          edited.qty = Number(answer);
          answered = true;
        }
        // No recipient on file (e.g. a supplier or customer without an email).
        if (code === 'recipient_missing') {
          const answer = window.prompt(tr('approvals.askRecipient'))?.trim();
          if (!answer) return null;
          if (!ONE_ADDRESS.test(answer)) { toast.error(tr('approvals.badRecipient')); return null; }
          edited.to = answer;
          answered = true;
        }
        if (!answered) throw err;
        request = { ...request, edited_content: edited };
      } else if (code === 'financial_consent_required' && !request.financial_disclosure_approved) {
        if (!window.confirm(tr('approvals.confirmMoney', { recipient }))) return null;
        request = { ...request, financial_disclosure_approved: true };
      } else if (code === 'recipient_confirmation_required' && !request.recipient_approved) {
        if (!window.confirm(tr('approvals.confirmRecipient', { recipient }))) return null;
        request = { ...request, recipient_approved: true };
      } else {
        throw err;
      }
    }
  }
  throw new Error(tr('approvals.approveFailed'));
}

/** Approve and tell the person what happened. Returns the message, or null if nothing was approved. */
export async function approveWithNotice(
  id: string, content: Record<string, unknown>, first?: ActionApprovalRequest,
): Promise<string | null> {
  try {
    const result = await approveDraft(id, content, first);
    if (!result) return null;
    const notice = approvalNotice(result);
    if (notice.severity === 'success') toast.success(notice.message); else toast(notice.message);
    return notice.message;
  } catch (err) {
    const message = err instanceof Error && err.message ? err.message : '';
    toast.error(message ? `${tr('approvals.approveFailed')}: ${message}` : tr('approvals.approveFailed'));
    return null;
  }
}
