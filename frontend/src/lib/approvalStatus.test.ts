import { describe, expect, it } from 'vitest';
import { approvalNotice, deliveryNotice, mentionsMoney } from './approvalStatus';

describe('approval result wording', () => {
  it('does not equate queued authorization with completed delivery', () => {
    const notice = approvalNotice({ draft_id: 'synthetic', status: 'approved', execution_status: 'queued' });
    expect(notice.severity).toBe('warning');
    expect(notice.message).toContain('not confirmed');
  });

  it('recognizes a provider acknowledgment only when explicitly reported', () => {
    expect(approvalNotice({ draft_id: 'synthetic', status: 'approved', execution_status: 'sent' }).severity).toBe('success');
  });

  it('prevents an already-processed result from being described as a fresh send', () => {
    const notice = approvalNotice({ draft_id: 'synthetic', status: 'approved', execution_status: 'sent', already_processed: true });
    expect(notice.severity).toBe('warning');
    expect(notice.message).toContain('already resolved');
  });

  it('treats missing or uncertain execution evidence as unverified', () => {
    expect(approvalNotice({ draft_id: 'synthetic', status: 'approved' }).severity).toBe('warning');
    expect(approvalNotice({ draft_id: 'synthetic', status: 'approved', execution_status: 'needs_reconciliation' }).message).toContain('not confirmed');
  });
});

describe('approved email delivery status', () => {
  it('calls a send done only when the server says sent', () => {
    expect(deliveryNotice({ delivery_status: 'sent', reason_code: null })).toEqual({ tone: 'success', label: 'Sent', reason: undefined });
    expect(deliveryNotice({ delivery_status: 'queued', reason_code: null }).tone).toBe('pending');
  });

  it('gives a plain reason for a failure', () => {
    const notice = deliveryNotice({ delivery_status: 'failed', reason_code: 'not_allowlisted' });
    expect(notice.tone).toBe('problem');
    expect(notice.label).toBe('Not sent');
    expect(notice.reason).toContain('allowed recipients list');
  });

  it('never presents an unconfirmed send as sent', () => {
    const notice = deliveryNotice({ delivery_status: 'needs_check', reason_code: 'uncertain' });
    expect(notice.tone).toBe('problem');
    expect(notice.reason).toContain('Sent folder');
    expect(deliveryNotice({ delivery_status: 'bogus' as never, reason_code: null }).label).toBe('Status unknown');
  });

  it('uses a generic reason for an unknown code', () => {
    expect(deliveryNotice({ delivery_status: 'failed', reason_code: 'W9_new_rule' }).reason).toBe('The safety check stopped it.');
  });

  it('spots money amounts in a draft', () => {
    expect(mentionsMoney('Total due', 'You owe $1,250.00')).toBe(true);
    expect(mentionsMoney('Saldo', 'Debe 1,250.00 pesos')).toBe(true);
    expect(mentionsMoney('Order', 'Ships Tuesday, 24 cases')).toBe(false);
  });
});
