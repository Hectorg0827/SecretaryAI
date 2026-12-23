import React from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api } from '../../lib/api';
import { button, cleanup, click, field, mockApi, render, setRole, type } from './logisticsTestHarness';
import { CustomsPortal } from './CustomsPortal';

afterEach(cleanup);
const PATH = '/api/logistics/customs-portal';
const saved = { connected: true, name: 'Broker', host: 'portal.example.test' };

describe('customs portal', () => {
  it('lets the owner save a sign-in without showing the password again', async () => {
    setRole('owner');
    let connected = false;
    mockApi({ [PATH]: () => (connected ? saved : { connected: false, name: null, host: null }) });
    const put = vi.spyOn(api, 'put').mockImplementation((async () => { connected = true; return {}; }) as typeof api.put);
    const node = await render(<CustomsPortal />);
    await click(button(node, 'Connect'));
    await type(field(node, 'Portal name'), 'Broker');
    await type(field(node, 'Sign-in page address'), 'https://portal.example.test');
    await type(field(node, 'User name'), 'u');
    await type(field(node, 'Password'), 'hush');
    await click(button(node, 'Save'));
    expect(put).toHaveBeenCalledWith(PATH, { name: 'Broker', url: 'https://portal.example.test', username: 'u', password: 'hush' });
    expect(node.textContent).toContain('Saved: Broker (portal.example.test)');
    expect(node.innerHTML).not.toContain('hush');
  });

  it.each([
    [{ signed_in: true, rows: [{ Container: 'MSCU1', Status: 'Released' }] }, 'MSCU1'],
    [{ signed_in: true, rows: [] }, 'does not mean you have no shipments'],
    [{ signed_in: false, rows: [] }, 'did not accept the sign-in'],
    [new Error('The portal could not be read.'), 'The portal could not be read.'],
  ])('tells staff what the portal answered', async (answer, words) => {
    setRole('back_office');
    mockApi({ [PATH]: saved }, { [`${PATH}/check`]: answer });
    const node = await render(<CustomsPortal />);
    expect(button(node, 'Change sign-in')).toBeUndefined();
    expect(button(node, 'Disconnect')).toBeUndefined();
    await click(button(node, 'Check portal now'));
    expect(node.textContent).toContain(words);
  });
});
