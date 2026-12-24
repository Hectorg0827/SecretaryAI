import { ApiError, apiFetch } from './client';

export interface Draft {
  id: string;
  action_type: string;
  content: Record<string, unknown>;
  status: 'pending' | 'approved' | 'rejected';
  created_at: string;
  created_by: string;
}

export async function getPendingActions(): Promise<{ drafts: Draft[] }> {
  return apiFetch<{ drafts: Draft[] }>('/api/actions/pending');
}

export interface ApprovalRequest {
  edited_content?: Record<string, unknown>;
  financial_disclosure_approved?: boolean;
  recipient_approved?: boolean;
}

/** What the person is asked while approving. Both answer null when they cancel. */
export interface ApprovalQuestions {
  ask: (question: string, keyboard: 'number-pad' | 'email-address') => Promise<string | null>;
  confirm: (question: string) => Promise<boolean>;
}

const ONE_ADDRESS = /^[^@,;<>\s]{1,64}@[^@,;<>\s]+\.[^@,;<>\s]+$/;

/**
 * Approve a draft, asking for whatever the server says is still needed: a
 * quantity, an address, consent to share amounts, or a check of a new address.
 * Returns null when the person cancels; the draft then stays pending.
 */
export async function approveAction(
  draft: Draft, { ask, confirm }: ApprovalQuestions,
): Promise<{ execution_status?: string } | null> {
  let request: ApprovalRequest = {};
  for (let attempt = 0; attempt < 6; attempt += 1) {
    try {
      return await apiFetch<{ execution_status?: string }>(`/api/actions/approve/${draft.id}`, {
        method: 'POST', body: JSON.stringify(request),
      });
    } catch (err) {
      if (!(err instanceof ApiError)) throw err;
      const recipient = typeof err.detail?.recipient === 'string' ? err.detail.recipient : 'this address';
      if (err.code === 'recipient_missing' || err.code === 'draft_incomplete') {
        const missing = Array.isArray(err.detail?.fields) ? err.detail.fields as unknown[] : [];
        const edited: Record<string, unknown> = { ...draft.content, ...request.edited_content };
        let answered = false;
        if (missing.includes('qty')) {
          const qty = (await ask(`How many cases of ${String(edited.product_name ?? 'this product')} should be ordered?`, 'number-pad'))?.trim();
          if (!qty) return null;
          if (!/^[1-9]\d{0,6}$/.test(qty)) throw new Error('Enter a whole number, such as 24. Nothing was sent.');
          edited.qty = Number(qty);
          answered = true;
        }
        if (err.code === 'recipient_missing') {
          const to = (await ask('Who should receive this email? Enter one email address.', 'email-address'))?.trim();
          if (!to) return null;
          if (!ONE_ADDRESS.test(to)) throw new Error('That is not a single valid email address. Nothing was sent.');
          edited.to = to;
          answered = true;
        }
        if (!answered) throw err;
        request = { ...request, edited_content: edited };
      } else if (err.code === 'financial_consent_required' && !request.financial_disclosure_approved) {
        if (!await confirm(`This message includes amounts, an invoice or a balance. Share them with ${recipient}?`)) return null;
        request = { ...request, financial_disclosure_approved: true };
      } else if (err.code === 'recipient_confirmation_required' && !request.recipient_approved) {
        if (!await confirm(`Lion BI has not emailed ${recipient} for you before. Is this address right?`)) return null;
        request = { ...request, recipient_approved: true };
      } else {
        throw err;
      }
    }
  }
  throw new Error('This draft could not be approved. Please open it on the website.');
}

export async function rejectAction(draftId: string, reason?: string): Promise<void> {
  await apiFetch(`/api/actions/reject/${draftId}`, {
    method: 'POST',
    body: JSON.stringify({ reason }),
  });
}
