import { act } from 'react';
import { Simulate } from 'react-dom/test-utils';

/** Types into a search box and takes the highlighted choice with Enter, as a person would. */
export async function pick(element: Element | null | undefined, text: string) {
  if (!element) throw new Error('Search box was not found');
  const input = element as HTMLInputElement;
  await act(async () => { input.value = text; Simulate.change(input); });
  for (let i = 0; i < 3; i += 1) await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
  await act(async () => { Simulate.keyDown(input, { key: 'Enter' }); });
}
