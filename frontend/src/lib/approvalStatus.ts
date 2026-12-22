import type { ActionApprovalResult, DeliveryStatus, RecentDelivery } from './api';
import { tr, type TranslationKey } from './i18n';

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

export type DeliveryNotice = {
  tone: 'success' | 'pending' | 'problem';
  label: string;
  /** Plain reason for a failure or a retry, when there is one. */
  reason?: string;
};

const DELIVERY_LABEL: Record<DeliveryStatus, TranslationKey> = {
  not_queued: 'delivery.status.notQueued',
  queued: 'delivery.status.queued',
  paused: 'delivery.status.paused',
  sending: 'delivery.status.sending',
  retrying: 'delivery.status.retrying',
  sent: 'delivery.status.sent',
  failed: 'delivery.status.failed',
  needs_check: 'delivery.status.needsCheck',
  unknown: 'delivery.status.unknown',
};

const DELIVERY_REASON: Record<string, TranslationKey> = {
  kill_switch: 'delivery.reason.killSwitch',
  not_allowlisted: 'delivery.reason.notAllowlisted',
  financial_not_approved: 'delivery.reason.financial',
  sensitive_data: 'delivery.reason.sensitive',
  rate_limited: 'delivery.reason.rateLimited',
  no_mailbox: 'delivery.reason.noMailbox',
  mailbox_unavailable: 'delivery.reason.mailboxUnavailable',
  provider_rejected: 'delivery.reason.providerRejected',
  delivery_disabled: 'delivery.reason.deliveryDisabled',
  approver_not_authorized: 'delivery.reason.approver',
  uncertain: 'delivery.reason.uncertain',
};

/** What happened to an approved email, in the person's language. */
export function deliveryNotice(item: Pick<RecentDelivery, 'delivery_status' | 'reason_code'>): DeliveryNotice {
  const status: DeliveryStatus = item.delivery_status in DELIVERY_LABEL ? item.delivery_status : 'unknown';
  const tone = status === 'sent' ? 'success'
    : status === 'failed' || status === 'needs_check' || status === 'not_queued' || status === 'unknown'
      ? 'problem' : 'pending';
  const reasonKey = item.reason_code ? DELIVERY_REASON[item.reason_code] ?? 'delivery.reason.other' : undefined;
  const reason = (status === 'failed' || status === 'needs_check' || status === 'retrying') && reasonKey
    ? tr(reasonKey) : undefined;
  return { tone, label: tr(DELIVERY_LABEL[status]), reason };
}

const MONEY = /(?:[$€£]\s?\d)|(?:\b\d[\d,]*(?:\.\d{2})?\s?(?:usd|eur|gbp|mxn|dollars|d[oó]lares|pesos)\b)/i;

/** True when a draft's text shows a money amount (the server's watchdog makes the final call). */
export function mentionsMoney(...parts: unknown[]): boolean {
  return parts.some((part) => typeof part === 'string' && MONEY.test(part));
}
