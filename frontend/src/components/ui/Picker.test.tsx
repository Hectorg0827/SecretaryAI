import { act, useState } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { Simulate } from 'react-dom/test-utils';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api } from '../../lib/api';
import { search } from '../../lib/pick';
import { CustomerPicker, Picker, ProductPicker } from './Picker';
import { pick } from './pickerTestHelper';

let root: Root; let box: HTMLDivElement;
const wait = async () => { for (let i = 0; i < 4; i += 1) await act(async () => { await new Promise((r) => setTimeout(r, 0)); }); };
const mount = async (node: JSX.Element) => { box = document.createElement('div'); document.body.append(box); root = createRoot(box); await act(async () => root.render(node)); };
const input = () => box.querySelector('input')!;
const options = () => [...box.querySelectorAll('[role=option]')].map((o) => o.textContent);
const type = async (text: string) => { await act(async () => { input().value = text; Simulate.change(input()); }); await wait(); };
afterEach(() => { act(() => root?.unmount()); box?.remove(); vi.restoreAllMocks(); localStorage.clear(); });

const PEOPLE = [{ id: '7', name: 'Dyckman Express', detail: 'New York, NY · Elena' }, { id: '8', name: 'Café Ñandú', detail: 'Bronx, NY' }, { id: '9', name: 'The Dyckman Bar' }];

describe('search', () => {
  it('finds words in any order, without accents, names that start with it first', () => {
    expect(search(PEOPLE, 'dyck').map((p) => p.id)).toEqual(['7', '9']);
    expect(search(PEOPLE, 'bronx cafe nandu').map((p) => p.id)).toEqual(['8']);
    expect(search(PEOPLE, 'zzz')).toEqual([]);
  });
});

describe('search box', () => {
  function Form({ typed = false, onPick = () => {} }: { typed?: boolean; onPick?: (id: string) => void }) {
    const [value, set] = useState('');
    return <form><label>Who<Picker label="Customer" required allowTyped={typed} choices={PEOPLE} value={value} onPick={(c) => { set(c?.id ?? ''); onPick(c?.id ?? ''); }} /></label></form>;
  }

  it('refuses text that was not chosen, then sends the id and shows the name', async () => {
    const got = vi.fn(); await mount(<Form onPick={got} />);
    await type('dyck');
    expect(input().checkValidity()).toBe(false);
    await act(async () => { (box.querySelectorAll('[role=option]')[1] as HTMLElement).click(); });
    expect(got).toHaveBeenLastCalledWith('9');
    expect(input().value).toBe('The Dyckman Bar');
    expect(input().checkValidity()).toBe(true);
    expect(options()).toEqual([]); // the label around it does not open it again
  });

  it('forgets the earlier choice as soon as something else is typed', async () => {
    const got = vi.fn(); await mount(<Form onPick={got} />);
    await pick(input(), 'cafe');
    expect(got).toHaveBeenLastCalledWith('8');
    await type('dyck');
    expect(got).toHaveBeenLastCalledWith('');
    expect(input().value).toBe('dyck');
  });

  it('works with the keyboard alone', async () => {
    const got = vi.fn(); await mount(<Form onPick={got} />);
    await type('dyck');
    await act(async () => { Simulate.keyDown(input(), { key: 'ArrowDown' }); });
    expect(input().getAttribute('aria-activedescendant')).toBe(box.querySelector('[aria-selected=true]')!.id);
    await act(async () => { Simulate.keyDown(input(), { key: 'Enter' }); });
    expect(got).toHaveBeenCalledWith('9');
  });

  it('keeps a code as typed only where that is allowed', async () => {
    const got = vi.fn(); await mount(<Form typed onPick={got} />);
    await type('NEW-1');
    expect(options()).toEqual(['Use “NEW-1” as typed']);
    await pick(input(), 'NEW-1');
    expect(got).toHaveBeenLastCalledWith('NEW-1');
  });
});

describe('lists from the server', () => {
  it('reads once for several boxes, shows where the customer is, and reads again after a failure', async () => {
    localStorage.setItem('secretary_token', 'one');
    const get = vi.spyOn(api, 'get').mockRejectedValueOnce(new Error('down'))
      .mockResolvedValue({ items: [{ id: '7', name: 'Dyckman Express', city: 'New York', state: 'NY', email: 'a@b.co', rep: 'Elena' }] });
    await mount(<CustomerPicker value="" onPick={() => {}} />);
    await type('d');
    expect(box.querySelector('[role=alert]')?.textContent).toContain('could not be read');
    await act(async () => { box.querySelector<HTMLButtonElement>('[role=alert] button')!.click(); }); await wait();
    expect(options()).toEqual(['Dyckman ExpressNew York, NY · Elena']);
    act(() => root.unmount()); box.remove();
    await mount(<CustomerPicker value="" onPick={() => {}} />); await type('d');
    expect(get).toHaveBeenCalledTimes(2);
  });

  it('never shows one person the list another sign-in read', async () => {
    localStorage.setItem('secretary_token', 'first');
    const get = vi.spyOn(api, 'get').mockResolvedValue({ items: [{ id: 'A', name: 'Mine' }] });
    await mount(<ProductPicker value="" onPick={() => {}} />); await type('m');
    act(() => root.unmount()); box.remove();
    localStorage.setItem('secretary_token', 'second');
    get.mockResolvedValue({ items: [] });
    await mount(<ProductPicker value="" onPick={() => {}} />); await type('m');
    expect(options()).toEqual(['Use “m” as typed']);
  });
});
