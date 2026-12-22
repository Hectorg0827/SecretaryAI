import type { ActionApprovalResult } from './api';
import { tr } from './i18n';

export type ApprovalNotice = { severity: 'success' | 'warning'; message: string };

/** Human authorization and downstream execution must never be conflated. */
export function approvalNotice(result: ActionApprovalResult): ApprovalNotice {
  if (result.already_processed) {
    return { severity: 'warning', message: tr('approval.alreadyResolved') };
  }
  switch (result.execution_status) {
    case 'sent':
      return { severity: 'success', message: tr('approval.sent') };
    case 'queued':
    case 'dispatched':
      return { severity: 'warning', message: tr('approval.queued') };
    case 'failed':
    case 'needs_reconciliation':
    case 'unsupported':
      return { severity: 'warning', message: tr('approval.notConfirmed') };
    default:
      return { severity: 'warning', message: tr('approval.unverified') };
  }
}
