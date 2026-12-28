import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api } from '../lib/api';
import { communications, type TriagedEmail } from '../lib/communicationsApi';
import EmailInbox, { ExtractionCard } from './EmailInbox';

let root: Root | undefined;
let container: HTMLDivElement | undefined;

async function flush() {
  for (let i = 0; i < 10; i += 1) {
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
  }
}

async function mount(node: React.ReactNode) {
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => { root?.render(node); });
  await flush();
  return container;
}

afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  root = undefined;
  container?.remove();
  container = undefined;
  vi.restoreAllMocks();
});

const EMAIL: TriagedEmail = {
  id: 't1', provider: 'outlook', from_name: 'Ana', from_email: 'ana@cliente.example',
  subject: 'Queja: cajas dañadas', snippet: 'Llegaron 3 cajas rotas', received_at: null,
  language: 'es', category: 'customer_problem', confidence: '0.900', method: 'keyword_rule',
  signals: ['keyword: queja'], priority: 'high', matters: true,
  suggested_action: { kind: 'draft_reply', module: 'drafts', label: 'Draft a reply to the customer for your approval' },
  status: 'open', attachment_names: [], created_at: '2026-12-22T10:00:00Z',
};

function click(el: Element | null | undefined) {
  if (!el) throw new Error('element missing');
  return act(async () => { (el as HTMLElement).click(); });
}

async function mountMailbox() {
  vi.spyOn(communications, 'center').mockRejectedValue(new Error('No center'));
  const el = await mount(<EmailInbox />);
  await click(Array.from(el.querySelectorAll('button')).find(b => b.textContent === 'Email'));
  await flush();
  return el;
}

const ACTION = {
  id: 'a1', triage_id: EMAIL.id, kind: 'service', title: 'Review damage', department: 'Service',
  priority: 'high', next_action: 'Check delivery evidence', due_date: null, amount: null,
  evidence: 'Three cases', preview: '¿Qué cantidad?', status: 'open', assigned_to: null,
  snooze_until: null, source: EMAIL,
};
const CENTER = {
  items: [ACTION], monitoring: true, level: 2, can_manage: false, last_sync: null,
  impact: { detected: 1, completed: 0, assigned: 0 }, last_error: null, members: [],
};

describe('Email actions', () => {
  it('shows a suggestion on entry, preserves its source and requires separate approval', async () => {
    vi.spyOn(communications, 'center').mockResolvedValue(CENTER);
    vi.spyOn(communications, 'extractions').mockResolvedValue({ items: [] });
    const draft = vi.spyOn(communications, 'draftReply').mockResolvedValue({
      draft_id: 'd3', status: 'pending', content: { to: EMAIL.from_email, subject: EMAIL.subject,
        body: '¿Qué cantidad?', language: 'es', generated_by: 'template' },
    });
    const approve = vi.spyOn(api.actions, 'approve');
    const el = await mount(<EmailInbox />);
    expect(el.textContent).toContain('Review damage');
    expect(el.textContent).not.toContain('Monitoring settings');
    expect(el.querySelector('[aria-label="Delegate"]')).toBeNull();
    await click(el.querySelector('[aria-expanded="false"]'));
    await flush();
    expect(el.textContent).toContain(EMAIL.snippet);
    await click(Array.from(el.querySelectorAll('button')).find(b => b.textContent === 'Create draft for approval'));
    await flush();
    expect(draft).toHaveBeenCalledWith(EMAIL.id, 'es', '', ACTION.preview);
    expect(el.querySelector('[data-testid="draft-editor"]')).toBeTruthy();
    expect(approve).not.toHaveBeenCalled();
  });

  it('refreshes after completion and keeps closed actions available for review', async () => {
    const read = vi.spyOn(communications, 'center').mockResolvedValueOnce(CENTER)
      .mockResolvedValue({ ...CENTER, items: [{ ...ACTION, status: 'done' }] });
    const patch = vi.spyOn(communications, 'updateAction').mockResolvedValue({});
    const el = await mount(<EmailInbox />);
    await click(Array.from(el.querySelectorAll('button')).find(b => b.textContent === 'Complete'));
    await flush();
    expect(patch).toHaveBeenCalledWith('a1', { status: 'done' });
    expect(read).toHaveBeenCalledTimes(2);
    expect(el.querySelector('[data-testid="mail-action"]')).toBeNull();
    await click(Array.from(el.querySelectorAll('button')).find(b => b.textContent === 'Closed (1)'));
    expect(el.textContent).toContain('Reopen');
  });

  it('uses the recipient of sent mail instead of replying to the connected mailbox', async () => {
    const recipient = 'delivery@example.com';
    vi.spyOn(communications, 'center').mockResolvedValue({ ...CENTER, items: [
      { ...ACTION, source: { ...EMAIL, direction: 'sent', recipient_email: recipient } },
    ] });
    vi.spyOn(communications, 'extractions').mockResolvedValue({ items: [] });
    const draft = vi.spyOn(communications, 'draftWritten').mockResolvedValue({
      draft_id: 'd4', status: 'pending', content: { to: recipient, subject: EMAIL.subject,
        body: '¿Qué cantidad?', language: 'es', generated_by: 'user' },
    });
    const el = await mount(<EmailInbox />);
    await click(el.querySelector('[aria-expanded="false"]'));
    await flush();
    await click(Array.from(el.querySelectorAll('button')).find(b => b.textContent === 'Create draft for approval'));
    await flush();
    expect(draft).toHaveBeenCalledWith({ to: recipient, subject: 'Re: ' + EMAIL.subject, body: ACTION.preview, language: 'es' });
  });
});

describe('EmailInbox', () => {
  it('shows only what matters with one suggested action each', async () => {
    vi.spyOn(communications, 'triage').mockResolvedValue({ items: [EMAIL], counts: { customer_problem: 1 }, total: 1 });
    const el = await mountMailbox();
    const rows = el.querySelectorAll('[data-testid="email-row"]');
    expect(rows).toHaveLength(1);
    expect(rows[0].textContent).toContain('Draft a reply to the customer');
    expect(el.textContent).toContain('Customer problems (1)');
  });

  it('says how many emails are hidden and opens them', async () => {
    const newsletter = { ...EMAIL, id: 't2', category: 'other' as const, matters: false, subject: 'Newsletter' };
    const list = vi.spyOn(communications, 'triage').mockImplementation(async (tab) => (
      tab === 'other' ? { items: [newsletter], counts: {}, total: 1, other: 50 } : { items: [], counts: {}, total: 0, other: 50 }));
    const el = await mountMailbox();
    expect(el.textContent).toContain('Other (50)');
    await click(Array.from(el.querySelectorAll('button')).find((b) => b.textContent === 'See 50 other emails'));
    await flush();
    expect(list).toHaveBeenLastCalledWith('other');
    expect(el.querySelector('[data-testid="email-row"]')?.textContent).toContain('Newsletter');
  });

  it('asks for as many emails as the count can show', async () => {
    const get = vi.spyOn(api, 'get').mockResolvedValue({ items: [], counts: {}, total: 0, other: 500 });
    await communications.triage('other');
    expect(get).toHaveBeenCalledWith('/api/communications/triage?limit=500&category=other');
    expect((await mountMailbox()).textContent).toContain('Other (500+)');
  });

  it('drafts a Spanish reply and approves it through the approval queue', async () => {
    vi.spyOn(communications, 'triage').mockResolvedValue({ items: [EMAIL], counts: {}, total: 1 });
    vi.spyOn(communications, 'extractions').mockResolvedValue({ items: [] });
    const draftSpy = vi.spyOn(communications, 'draftReply').mockResolvedValue({
      draft_id: 'd1', status: 'pending',
      content: { to: 'ana@cliente.example', subject: 'RE: Queja', body: 'Hola Ana:', language: 'es', generated_by: 'template' },
    });
    const approveSpy = vi.spyOn(api.actions, 'approve').mockResolvedValue({
      draft_id: 'd1', status: 'approved', execution_status: 'queued',
    });
    const el = await mountMailbox();
    await click(el.querySelector('[data-testid="email-row"]'));
    await flush();
    const draftButton = Array.from(el.querySelectorAll('button')).find((b) => b.textContent === 'Draft reply');
    await click(draftButton);
    await flush();
    expect(draftSpy).toHaveBeenCalledWith('t1', 'es', '');
    expect(el.querySelector('[data-testid="draft-editor"]')?.textContent).toContain('Nothing is sent until you approve it');
    const approveButton = Array.from(el.querySelectorAll('button')).find((b) => b.textContent === 'Approve & send');
    await click(approveButton);
    await flush();
    expect(approveSpy).toHaveBeenCalledWith('d1');
  });

  it('shows a load error instead of an empty inbox', async () => {
    vi.spyOn(communications, 'triage').mockRejectedValue(new Error('Email triage is unavailable'));
    const el = await mountMailbox();
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('Email triage is unavailable');
    expect(el.textContent).not.toContain('Nothing needs your attention');
  });

  it('extraction card shows each field with its source and the target module', async () => {
    const onReview = vi.fn();
    const el = await mount(
      <ExtractionCard
        onReview={onReview}
        ex={{
          id: 'x1', triage_id: 't1', filename: 'invoice.pdf', doc_kind: 'invoice', classification_confidence: '0.9',
          route_module: 'cost_check', fields: { total_amount: '12450.10' },
          provenance: { total_amount: { file: 'invoice.pdf', location: 'line 8', excerpt: 'Total Due: USD 12,450.10' } },
          items: [], warnings: ['Currency not stated clearly'], status: 'pending_review',
        }}
      />,
    );
    expect(el.textContent).toContain('12450.10');
    expect(el.textContent).toContain('line 8');
    expect(el.textContent).toContain('Goes to: Cost check');
    expect(el.textContent).toContain('Currency not stated clearly');
    await click(Array.from(el.querySelectorAll('button')).find((b) => b.textContent?.startsWith('Looks right')));
    expect(onReview).toHaveBeenCalledWith('x1', 'accepted');
  });

  it('resets the reply editor when a new draft is generated', async () => {
    vi.spyOn(communications, 'triage').mockResolvedValue({ items: [EMAIL], counts: {}, total: 1 });
    vi.spyOn(communications, 'extractions').mockResolvedValue({ items: [] });
    vi.spyOn(communications, 'draftReply')
      .mockResolvedValueOnce({
        draft_id: 'd1', status: 'pending',
        content: { to: 'ana@cliente.example', subject: 'RE: Queja', body: 'Hola Ana:', language: 'es', generated_by: 'template' },
      })
      .mockResolvedValueOnce({
        draft_id: 'd2', status: 'pending',
        content: { to: 'ana@cliente.example', subject: 'Re: Queja', body: 'Hello Ana,', language: 'en', generated_by: 'template' },
      });
    const approveSpy = vi.spyOn(api.actions, 'approve').mockResolvedValue({
      draft_id: 'd2', status: 'approved', execution_status: 'queued',
    });
    const el = await mountMailbox();
    await click(el.querySelector('[data-testid="email-row"]'));
    await flush();
    const draftButton = () => Array.from(el.querySelectorAll('button')).find((b) => b.textContent === 'Draft reply');
    await click(draftButton());
    await flush();
    expect((el.querySelector('textarea[aria-label="Message"]') as HTMLTextAreaElement).value).toBe('Hola Ana:');
    await click(draftButton());
    await flush();
    expect((el.querySelector('textarea[aria-label="Message"]') as HTMLTextAreaElement).value).toBe('Hello Ana,');
    expect((el.querySelector('input[aria-label="Subject"]') as HTMLInputElement).value).toBe('Re: Queja');
    await click(Array.from(el.querySelectorAll('button')).find((b) => b.textContent === 'Approve & send'));
    await flush();
    expect(approveSpy).toHaveBeenCalledWith('d2');
  });

  it('shows every extracted price-list line with its source before acceptance', async () => {
    const el = await mount(
      <ExtractionCard
        onReview={vi.fn()}
        ex={{
          id: 'x2', triage_id: null, filename: 'prices.csv', doc_kind: 'price_list', classification_confidence: '0.85',
          route_module: 'cost_check', fields: { line_count: 2 }, provenance: {},
          items: [
            { sku: 'R1', product: 'Rioja Crianza', price: '45.50', currency: 'USD',
              source: { file: 'prices.csv', location: "row 2, column 'FOB Price'" } },
            { sku: 'A2', product: 'Albarino', price: '19.99', currency: 'USD',
              source: { file: 'prices.csv', location: "row 3, column 'FOB Price'" } },
          ],
          warnings: [], status: 'pending_review',
        }}
      />,
    );
    const table = el.querySelector('[data-testid="extracted-lines"]');
    expect(table?.querySelectorAll('tbody tr')).toHaveLength(2);
    expect(table?.textContent).toContain('Rioja Crianza');
    expect(table?.textContent).toContain('45.50');
    expect(table?.textContent).toContain('19.99');
    expect(table?.textContent).toContain("row 3, column 'FOB Price'");
  });
});
