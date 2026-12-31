import React from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api } from '../../lib/api';
import { ParcelLookup } from '../logistics/ParcelLookup';
import { button, byLabel, cleanup, click, flush, mockApi, render, type } from '../logistics/logisticsTestHarness';
import { BusinessConnections } from './BusinessConnections';

afterEach(cleanup);

const PATH = '/api/company-connections';
const status = (over = {}) => ({
  shopify: { connected: false, shop_domain: null }, fedex: { connected: false },
  ups: { connected: false }, dhl: { connected: false }, ...over,
});

describe('store and carrier connections', () => {
  it('sends the typed Shopify keys once and shows the result', async () => {
    let connected = false;
    mockApi({ [PATH]: () => status(connected ? { shopify: { connected: true, shop_domain: 'a.myshopify.com' } } : {}) });
    const put = vi.spyOn(api, 'put').mockImplementation((async () => { connected = true; return {}; }) as typeof api.put);
    const node = await render(<BusinessConnections canManage />);
    const row = node.querySelector('[data-testid="connection-shopify"]')!;
    await click(button(row, 'Connect'));
    await type(byLabel(row, 'Store address'), 'a.myshopify.com');
    await type(byLabel(row, 'Client ID'), 'cid');
    await type(byLabel(row, 'Client secret'), 'hush');
    expect((byLabel(row, 'Client secret') as HTMLInputElement).type).toBe('password');
    await click(button(row, 'Check and save'));
    await flush();
    expect(put).toHaveBeenCalledWith(`${PATH}/shopify`, { shop_domain: 'a.myshopify.com', client_id: 'cid', client_secret: 'hush' });
    expect(node.textContent).toContain('Shopify is connected.');
    expect(row.textContent).toContain('a.myshopify.com');
    expect(node.innerHTML).not.toContain('hush');
  });

  it('shows why keys were refused and stays not connected', async () => {
    mockApi({ [PATH]: status() });
    vi.spyOn(api, 'put').mockRejectedValue(new Error('DHL did not accept these keys'));
    const node = await render(<BusinessConnections canManage />);
    const row = node.querySelector('[data-testid="connection-dhl"]')!;
    await click(button(row, 'Connect'));
    await type(byLabel(row, 'API key'), 'bad');
    await click(button(row, 'Check and save'));
    expect(row.textContent).toContain('DHL did not accept these keys');
    expect(row.textContent).toContain('Not connected');
  });

  it('gives staff the status without buttons, and never guesses when it is unavailable', async () => {
    mockApi({ [PATH]: status({ ups: { connected: true } }) });
    const node = await render(<BusinessConnections canManage={false} />);
    expect(node.querySelectorAll('button')).toHaveLength(0);
    expect(node.textContent).toContain('Only the owner can connect');
    await cleanup();
    mockApi({ [PATH]: new Error('down') });
    const failed = await render(<BusinessConnections canManage />);
    expect(failed.textContent).toContain('cannot be checked right now');
    expect(failed.textContent).not.toContain('Not connected');
  });
});

describe('parcel lookup', () => {
  const parcel = (over = {}) => ({ tracking_number: '1Z', carrier: 'ups', status: 'I', description: 'On the way',
    estimated_delivery: '', last_location: 'Miami', events: [], ...over });
  it.each([
    [parcel(), 'UPS: On the way'],
    [parcel({ status: 'credentials_not_configured', description: '' }), 'UPS is not connected yet'],
    [parcel({ status: 'error', description: '' }), 'UPS has no answer for this number'],
  ])('reports what the carrier said', async (answer, words) => {
    const { post } = mockApi({}, { [`${PATH}/track`]: answer });
    const node = await render(<ParcelLookup />);
    await type(byLabel(node, 'Tracking number'), '1Z999AA10123456784');
    await click(button(node, 'Track'));
    expect(post).toHaveBeenCalledWith(`${PATH}/track`, { tracking_number: '1Z999AA10123456784' });
    expect(node.textContent).toContain(words);
  });
});
