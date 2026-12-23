import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  pending: vi.fn(), recent: vi.fn(), approve: vi.fn(),
  toast: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
}));

vi.mock('../../lib/api', () => ({
  api: { actions: { pending: mocks.pending, recent: mocks.recent, approve: mocks.approve, reject: vi.fn() } },
}));
vi.mock('../../hooks/useAuth', () => ({ useAuth: () => ({ canApprove: true }) }));
vi.mock('react-hot-toast', () => ({ default: mocks.toast }));

import { useLanguageStore } from '../../lib/i18n';
import { PendingApprovals, RecentDeliveries } from './PendingApprovals';

let root: Root | undefined;
const originalConfirm = window.confirm;
const originalPrompt = window.prompt;
let container: HTMLDivElement | undefined;

async function render(element: React.ReactElement) {
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => { root?.render(element); });
  await act(async () => { await Promise.resolve(); await Promise.resolve(); });
  return container;
}

const recentItems = [
  { draft_id: 'd1', action_type: 'email_reply', recipient: 'buyer@customer.test', subject: 'Re: order',
    approved_at: '2026-12-22T10:00:00Z', delivery_status: 'sent', reason_code: null, attempts: 1,
    next_attempt_at: null, sent_at: '2026-12-22T10:02:00Z' },
  { draft_id: 'd2', action_type: 'purchase_order', recipient: 'orders@supplier.test', subject: 'Purchase order: 24 x Gin',
    approved_at: '2026-12-22T10:00:00Z', delivery_status: 'failed', reason_code: 'not_allowlisted', attempts: 1,
    next_attempt_at: null, sent_at: null },
  { draft_id: 'd3', action_type: 'draft_collection_reminder', recipient: 'ap@customer.test', subject: 'Reminder',
    approved_at: '2026-12-22T10:00:00Z', delivery_status: 'queued', reason_code: null, attempts: 0,
    next_attempt_at: null, sent_at: null },
];

beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  vi.clearAllMocks();
  localStorage.clear();
  useLanguageStore.setState({ lang: 'en' });
  mocks.pending.mockResolvedValue({ drafts: [] });
  mocks.recent.mockResolvedValue({ items: recentItems, automation_paused: false });
});

afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  root = undefined;
  container?.remove();
  container = undefined;
  vi.restoreAllMocks();
  window.confirm = originalConfirm;
  window.prompt = originalPrompt;
});

describe('approved email status where drafts are approved', () => {
  it('shows sent, not sent with a plain reason, and waiting', async () => {
    const node = await render(<RecentDeliveries />);
    const rows = [...node.querySelectorAll('[data-testid="recent-delivery"]')].map((r) => r.textContent ?? '');
    expect(rows).toHaveLength(3);
    expect(rows[0]).toContain('Sent');
    expect(rows[1]).toContain('Not sent');
    expect(rows[1]).toContain('not on your allowed recipients list');
    expect(rows[2]).toContain('Waiting to send');
  });

  it('shows the status in Spanish', async () => {
    useLanguageStore.setState({ lang: 'es' });
    const node = await render(<RecentDeliveries />);
    const text = node.textContent ?? '';
    expect(text).toContain('Aprobados recientemente');
    expect(text).toContain('Enviado');
    expect(text).toContain('No enviado');
    expect(text).toContain('Esperando envío');
  });

  it('says when automation is paused and when status cannot be read', async () => {
    mocks.recent.mockResolvedValueOnce({ items: recentItems, automation_paused: true });
    const node = await render(<RecentDeliveries />);
    expect(node.textContent).toContain('Automation is paused');
    await act(async () => root?.unmount());
    root = undefined;
    container?.remove();
    mocks.recent.mockRejectedValueOnce(new Error('offline'));
    const failed = await render(<RecentDeliveries />);
    expect(failed.textContent).toContain('Sending status is unavailable');
  });

  it('asks for a missing recipient, then approves with it filled in', async () => {
    mocks.pending.mockResolvedValue({ drafts: [{
      id: 'po-1', action_type: 'purchase_order', status: 'pending', created_at: '2026-12-22T09:00:00Z',
      content: { product_name: 'Gin', qty: 24, to: '', subject: 'Purchase order: 24 x Gin', body: 'Please accept.' },
    }] });
    const missing = Object.assign(new Error('Add the recipient'), { code: 'recipient_missing' });
    mocks.approve.mockRejectedValueOnce(missing)
      .mockResolvedValueOnce({ draft_id: 'po-1', status: 'edited_and_approved', execution_status: 'queued' });
    window.confirm = vi.fn().mockReturnValue(true);
    window.prompt = vi.fn().mockReturnValue('orders@supplier.test');
    const node = await render(<PendingApprovals />);
    expect(node.textContent).toContain('Purchase Order');
    const approveButton = [...node.querySelectorAll('button')].find((b) => b.textContent?.includes('Approve'));
    await act(async () => { approveButton?.click(); });
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    expect(mocks.approve).toHaveBeenCalledTimes(2);
    expect(mocks.approve.mock.calls[1][1]).toMatchObject({ edited_content: { to: 'orders@supplier.test', qty: 24 } });
    expect(mocks.toast).toHaveBeenCalled();
  });

  it.each([
    ['24', { to: 'orders@supplier.test', qty: 24 }],
    ['2.5', null],
  ])('asks how many to order when an automatic order has no quantity (%s)', async (quantity, expected) => {
    mocks.pending.mockResolvedValue({ drafts: [{
      id: 'po-2', action_type: 'purchase_order', status: 'pending', created_at: '2026-12-22T09:00:00Z',
      content: { product_name: 'Gin', qty: null, to: '', subject: 'Purchase order: ? x Gin', body: 'Please accept.' },
    }] });
    mocks.approve.mockRejectedValueOnce(Object.assign(new Error('Add details'), {
      code: 'recipient_missing', detail: { code: 'recipient_missing', fields: ['to', 'qty'] } }));
    if (expected) {
      mocks.approve.mockResolvedValueOnce({ draft_id: 'po-2', status: 'edited_and_approved', execution_status: 'queued' });
    }
    window.confirm = vi.fn().mockReturnValue(true);
    window.prompt = vi.fn().mockReturnValueOnce(quantity).mockReturnValueOnce('orders@supplier.test');
    const node = await render(<PendingApprovals />);
    const approveButton = [...node.querySelectorAll('button')].find((b) => b.textContent?.includes('Approve'));
    await act(async () => { approveButton?.click(); });
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    if (expected) expect(mocks.approve.mock.calls[1][1]).toMatchObject({ edited_content: expected });
    else expect(mocks.approve).toHaveBeenCalledTimes(1);
  });

  it('asks for consent when the server finds financial details, then retries with it', async () => {
    mocks.pending.mockResolvedValue({ drafts: [{
      id: 'r-1', action_type: 'email_reply', status: 'pending', created_at: '2026-12-22T09:00:00Z',
      content: { to: 'buyer@customer.test', subject: 'Your account', body: 'Please find your invoice attached.' },
    }] });
    const needsConsent = () => Object.assign(new Error('Confirm sharing'), {
      code: 'financial_consent_required', status: 422,
      detail: { code: 'financial_consent_required', recipient: 'buyer@customer.test' } });
    mocks.approve.mockRejectedValueOnce(needsConsent())
      .mockRejectedValueOnce(needsConsent())
      .mockResolvedValueOnce({ draft_id: 'r-1', status: 'approved', execution_status: 'queued' });
    // 1st click: approve OK, consent Cancel -> nothing approved, card stays.
    const confirm = vi.fn().mockReturnValueOnce(true).mockReturnValueOnce(false);
    window.confirm = confirm;
    const node = await render(<PendingApprovals />);
    const approveButton = () => [...node.querySelectorAll('button')].find((b) => b.textContent?.includes('Approve'));
    await act(async () => { approveButton()?.click(); });
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    expect(confirm).toHaveBeenCalledTimes(2);
    expect(String(confirm.mock.calls[1][0])).toContain('buyer@customer.test');
    expect(mocks.approve).toHaveBeenCalledTimes(1);
    expect(mocks.approve.mock.calls[0]).toEqual(['r-1']);
    expect(node.textContent).toContain('Please find your invoice attached.');
    expect(mocks.toast.error).not.toHaveBeenCalled();

    // 2nd click: both OK -> the retry carries the consent and is queued.
    confirm.mockReturnValue(true);
    await act(async () => { approveButton()?.click(); });
    await act(async () => { await Promise.resolve(); await Promise.resolve(); await Promise.resolve(); });
    expect(mocks.approve).toHaveBeenCalledTimes(3);
    expect(mocks.approve.mock.calls[2]).toEqual(['r-1', { financial_disclosure_approved: true }]);
    expect(mocks.toast).toHaveBeenCalled(); // "queued" notice; the card is removed
  });

  it('chains a missing recipient and the financial consent in one approval', async () => {
    mocks.pending.mockResolvedValue({ drafts: [{
      id: 'r-2', action_type: 'email_reply', status: 'pending', created_at: '2026-12-22T09:00:00Z',
      content: { to: '', subject: 'Balance', body: 'Your balance due is attached.' },
    }] });
    mocks.approve
      .mockRejectedValueOnce(Object.assign(new Error('Add the recipient'), { code: 'recipient_missing' }))
      .mockRejectedValueOnce(Object.assign(new Error('Confirm sharing'), { code: 'financial_consent_required' }))
      .mockResolvedValueOnce({ draft_id: 'r-2', status: 'edited_and_approved', execution_status: 'queued' });
    window.confirm = vi.fn().mockReturnValue(true);
    window.prompt = vi.fn().mockReturnValue('ap@customer.test');
    const node = await render(<PendingApprovals />);
    const approveButton = [...node.querySelectorAll('button')].find((b) => b.textContent?.includes('Approve'));
    await act(async () => { approveButton?.click(); });
    await act(async () => { await Promise.resolve(); await Promise.resolve(); await Promise.resolve(); });
    expect(mocks.approve).toHaveBeenCalledTimes(3);
    expect(mocks.approve.mock.calls[2][1]).toMatchObject({
      financial_disclosure_approved: true, edited_content: { to: 'ap@customer.test' } });
  });
});
