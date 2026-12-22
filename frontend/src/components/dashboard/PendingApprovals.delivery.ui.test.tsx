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

  it('asks before sharing money amounts and sends that consent', async () => {
    mocks.pending.mockResolvedValue({ drafts: [{
      id: 'r-1', action_type: 'email_reply', status: 'pending', created_at: '2026-12-22T09:00:00Z',
      content: { to: 'buyer@customer.test', subject: 'Balance', body: 'You owe $1,250.00.' },
    }] });
    mocks.approve.mockResolvedValue({ draft_id: 'r-1', status: 'approved', execution_status: 'queued' });
    const confirm = vi.fn().mockReturnValueOnce(true).mockReturnValueOnce(false);
    window.confirm = confirm;
    const node = await render(<PendingApprovals />);
    const approveButton = [...node.querySelectorAll('button')].find((b) => b.textContent?.includes('Approve'));
    await act(async () => { approveButton?.click(); });
    expect(confirm).toHaveBeenCalledTimes(2);
    expect(mocks.approve).not.toHaveBeenCalled(); // Cancel keeps the draft waiting
    confirm.mockReturnValue(true);
    await act(async () => { approveButton?.click(); });
    await act(async () => { await Promise.resolve(); });
    expect(mocks.approve).toHaveBeenCalledWith('r-1', { financial_disclosure_approved: true });
  });
});
