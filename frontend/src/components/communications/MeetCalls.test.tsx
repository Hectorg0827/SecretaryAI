import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { communications } from '../../lib/communicationsApi';
import { meet, type CallReview } from '../../lib/meetApi';
import { MeetCalls } from './MeetCalls';

let root: Root | undefined;
let container: HTMLDivElement | undefined;

async function flush() {
  for (let i = 0; i < 5; i += 1) await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
}

const saved = vi.fn();
async function mount() {
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => {
    root?.render(<MeetCalls onTasksSaved={saved} renderDraft={(d) => <p data-testid="draft">{d.draft_id}</p>} />);
  });
  await flush();
  return container;
}

function button(el: HTMLElement, text: string) {
  const found = Array.from(el.querySelectorAll('button')).find((b) => b.textContent === text);
  if (!found) throw new Error(`no button ${text}`);
  return found;
}
async function click(target: HTMLElement) {
  await act(async () => { target.click(); });
  await flush();
}
async function type(el: HTMLElement, label: string, value: string) {
  const input = el.querySelector<HTMLInputElement>(`[aria-label="${label}"]`)!;
  await act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, value);
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
}

afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  root = undefined;
  container?.remove();
  vi.restoreAllMocks();
  saved.mockClear();
  window.history.replaceState({}, '', '/');
});

const CALLS = [
  { id: 'c1', started_at: '2026-12-22T15:00:00Z', ended_at: '2026-12-22T15:30:00Z', people: ['Ana'], has_transcript: true },
  { id: 'c2', started_at: '2026-12-21T15:00:00Z', ended_at: '2026-12-21T15:30:00Z', people: [], has_transcript: false },
];
const task = (title: string) => ({ title, owner_name: null, due_date: null, quote: `quote ${title}` });
const REVIEW: CallReview = {
  language: 'es', summary: ['Prices agreed.'], tasks: [task('One'), task('Two')],
  email: { subject: 'Gracias', body: 'Gracias por la llamada.' }, complete: true, call_date: '2026-12-22',
};

async function openReview(review = REVIEW) {
  vi.spyOn(meet, 'status').mockResolvedValue({ available: true, connected: true });
  vi.spyOn(meet, 'calls').mockResolvedValue({ items: CALLS });
  vi.spyOn(meet, 'review').mockResolvedValue(review);
  const el = await mount();
  await click(button(el, 'Show my recent calls'));
  await click(button(el, 'Review with Lola'));
  return el;
}

describe('MeetCalls', () => {
  it('stays out of the way when Google Meet is not set up or fails', async () => {
    vi.spyOn(meet, 'status').mockResolvedValueOnce({ available: false, connected: false });
    expect((await mount()).textContent).toBe('');
    await act(async () => root?.unmount());
    vi.spyOn(meet, 'status').mockRejectedValue(new Error('down'));
    expect((await mount()).textContent).toBe('');
  });

  it('offers to connect and refuses a sign-in address that is not Google', async () => {
    vi.spyOn(meet, 'status').mockResolvedValue({ available: true, connected: false });
    vi.spyOn(meet, 'connectUrl').mockResolvedValue({ url: 'https://evil.example/accounts.google.com' });
    const el = await mount();
    const before = window.location.href;
    await click(button(el, 'Connect Google Meet'));
    expect(window.location.href).toBe(before);
  });

  it('saves only the checked tasks, as edited', async () => {
    const save = vi.spyOn(meet, 'saveTasks').mockResolvedValue({ created: 1 });
    const el = await openReview();
    expect(el.querySelectorAll('[data-testid="meet-call"]')[1].textContent).toContain('No transcript');
    expect(save).not.toHaveBeenCalled();
    await click(el.querySelector<HTMLElement>('[aria-label="Keep task 2"]')!);
    await type(el, 'Task 1', 'One, changed');
    await click(button(el, 'Save checked tasks'));
    expect(save.mock.calls[0][1]).toEqual([{ ...task('One'), title: 'One, changed' }]);
    expect(saved).toHaveBeenCalledOnce();
    expect(el.textContent).toContain('Saved to your follow-ups');
  });

  it('prepares the email for approval only after an address is typed', async () => {
    const draft = vi.spyOn(communications, 'draftWritten').mockResolvedValue({
      draft_id: 'd1', status: 'pending',
      content: { to: 'a@b.co', subject: '', body: '', language: 'es', generated_by: 'user' },
    });
    const el = await openReview();
    const prepare = button(el, 'Prepare for approval (does not send)');
    expect(prepare.disabled).toBe(true);
    await type(el, 'Send to', 'a@b.co');
    await click(prepare);
    expect(draft).toHaveBeenCalledWith({ to: 'a@b.co', subject: 'Gracias', body: 'Gracias por la llamada.', language: 'es' });
    expect(el.querySelector('[data-testid="draft"]')?.textContent).toBe('d1');
  });

  it('says when only part of a long call was read', async () => {
    const el = await openReview({ ...REVIEW, complete: false });
    expect(el.querySelector('[role="alert"]')?.textContent).toContain('only the first part');
  });
});
