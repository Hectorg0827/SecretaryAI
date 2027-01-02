import { pick } from '../ui/pickerTestHelper';
import React from 'react';
import { afterEach, describe, expect, it } from 'vitest';
import { button, byLabel, check, cleanup, click, flush, mockApi, render, setRole, type } from '../logistics/logisticsTestHarness';
import { RecallsPanel } from './RecallsPanel';

afterEach(cleanup);

const PATH = '/api/compliance/department/recalls';
const recall = (over = {}) => ({
  id: 'r1', sku: 'GIN', lot_code: 'L7', reason: 'Broken seals', severity: 'high', status: 'open',
  affected: { traceability_connected: false, shipments: [] },
  steps: [{ label: 'Stop selling', done: false }], opened_at: '2026-12-20T10:00:00Z', closed_at: null, ...over,
});

describe('recalls', () => {
  it('starts a recall and shows who received the lot', async () => {
    setRole('manager');
    const saved = recall({ affected: { traceability_connected: true, shipments: [
      { customer_id: 'c', customer_name: 'Test Bar', invoice_ref: 'INV-1', shipped_on: '2026-12-01', quantity_cases: '3' }] } });
    const { post } = mockApi({ [PATH]: { recalls: [] } }, { [PATH]: saved });
    const node = await render(<RecallsPanel />);
    expect(node.textContent).toContain('No recalls have been recorded.');
    await pick(byLabel(node, 'Product'), 'GIN');
    await type(byLabel(node, 'Lot number'), 'L7');
    await type(byLabel(node, 'What is wrong'), 'Broken seals');
    await click(button(node, 'Start recall'));
    expect(post).toHaveBeenCalledWith(PATH, { sku: 'GIN', lot_code: 'L7', reason: 'Broken seals', severity: 'undetermined' });
    expect(node.textContent).toContain('Test Bar: 3 cases, invoice INV-1');
  });

  it('ticks a step, and closes only with a written summary', async () => {
    setRole('owner');
    const { post } = mockApi({ [PATH]: { recalls: [recall()] } }, {
      [`${PATH}/r1/steps`]: recall({ steps: [{ label: 'Stop selling', done: true }] }),
      [`${PATH}/r1/status`]: recall({ status: 'closed' }),
    });
    const node = await render(<RecallsPanel />);
    expect(node.textContent).toContain('the app cannot say who received it');
    const box = node.querySelector('input[type="checkbox"]') as HTMLInputElement;
    await check(box);
    await flush();
    expect(post).toHaveBeenCalledWith(`${PATH}/r1/steps`, { step: 0, done: true });
    expect(box.checked).toBe(true);
    await click(button(node, 'Close recall'));
    expect(button(node, 'Save summary and close')!.disabled).toBe(true);
    await type(byLabel(node, 'Closing summary'), 'All cases were returned.');
    await click(button(node, 'Save summary and close'));
    expect(post).toHaveBeenCalledWith(`${PATH}/r1/status`, { status: 'closed', note: 'All cases were returned.' });
    expect(button(node, 'Close recall')).toBeUndefined();
  });

  it('is read-only for staff and never shows a failure as "no recalls"', async () => {
    setRole('back_office');
    mockApi({ [PATH]: { recalls: [recall()] } });
    const node = await render(<RecallsPanel />);
    expect(button(node, 'Start recall')).toBeUndefined();
    expect(button(node, 'Close recall')).toBeUndefined();
    await cleanup();
    setRole('owner');
    mockApi({ [PATH]: new Error('Compliance records unavailable') });
    const failed = await render(<RecallsPanel />);
    expect(failed.textContent).toContain('Compliance records unavailable');
    expect(failed.textContent).not.toContain('No recalls have been recorded.');
  });
});
