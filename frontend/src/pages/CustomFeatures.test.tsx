import React from 'react';
import { afterEach, describe, expect, it } from 'vitest';
import { button, byLabel, cleanup, click, mockApi, render, setRole, type } from '../components/logistics/logisticsTestHarness';
import { CustomFeatures } from './CustomFeatures';

afterEach(cleanup);

const LIST = '/api/feature-builder/recipes';
const ONE = `${LIST}/f1`;
const feature = (over = {}) => ({
  id: 'f1', title: 'Low stock watch', request_text: 'what is running low', trust_level: 'preview_only',
  spec: { template: 'low_stock', schedule: 'daily' }, recipe: { output: { from: 'items' } }, ...over,
});
const progress = (done: number) => ({ successful_previews: done, required_previews: 3, eligible_for_approval: done >= 3 });
const rows = { steps: { items: [{ product_name: 'Test Gin', weeks_remaining: null, stock_status: 'out_of_stock' }] } };

describe('custom features', () => {
  it('goes from a plain request to a tested feature the owner turns on and runs', async () => {
    setRole('owner');
    let tested = 0;
    const { post } = mockApi({ [LIST]: { recipes: [] }, [ONE]: () => ({ progress: progress(tested) }) }, {
      '/api/feature-builder/requests': feature(),
      [`${ONE}/preview`]: () => { tested += 1; return { preview: { status: 'succeeded', output: rows }, progress: progress(tested) }; },
      [`${ONE}/approve`]: feature({ trust_level: 'notify' }),
      [`${ONE}/run`]: rows,
    });
    const node = await render(<CustomFeatures />);
    await type(byLabel(node, 'What would you like to see?'), 'what is running low');
    await click(button(node, 'Create'));
    expect(post).toHaveBeenCalledWith('/api/feature-builder/requests', { request: 'what is running low' });
    expect(node.textContent).toContain('It does not run by itself yet');
    expect(button(node, 'Turn on')).toBeUndefined();
    for (let i = 0; i < 3; i += 1) await click(button(node, 'Test it'));
    expect(node.textContent).toContain('Test Gin');
    expect(node.textContent).toContain('Out of stock');
    expect(node.textContent).toContain('Tested 3 of 3 times');
    await click(button(node, 'Turn on'));
    await click(button(node, 'Run now'));
    expect(post).toHaveBeenLastCalledWith(`${ONE}/run`, {});
    expect(node.textContent).toContain('Test Gin');
  });

  it('lets a manager test but not turn on, and does not count a failed test', async () => {
    setRole('manager');
    mockApi({ [LIST]: { recipes: [feature()] }, [ONE]: { progress: progress(3) } }, {
      [`${ONE}/preview`]: { preview: { status: 'failed', output: null }, progress: progress(3) },
    });
    const node = await render(<CustomFeatures />);
    expect(button(node, 'Turn on')).toBeUndefined();
    expect(node.textContent).toContain('The owner can turn it on');
    await click(button(node, 'Test it'));
    expect(node.textContent).toContain('The test did not finish');
  });

  it('says when a request cannot be built, and when the list cannot load', async () => {
    setRole('owner');
    mockApi({ [LIST]: { recipes: [feature({ recipe: null, spec: { status: 'needs_human_design' }, title: 'Fly a drone' })] } });
    const node = await render(<CustomFeatures />);
    expect(node.textContent).toContain('cannot be built automatically yet');
    expect(button(node, 'Test it')).toBeUndefined();
    await cleanup();
    mockApi({ [LIST]: new Error('down') });
    expect((await render(<CustomFeatures />)).textContent).toContain('cannot be loaded right now');
  });
});
