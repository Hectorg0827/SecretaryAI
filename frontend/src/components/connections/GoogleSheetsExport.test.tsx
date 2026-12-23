import React from 'react';
import { afterEach, describe, expect, it } from 'vitest';
import { button, cleanup, click, mockApi, render, setRole } from '../logistics/logisticsTestHarness';
import { GoogleSheetsExport } from './GoogleSheetsExport';

afterEach(cleanup);
const PATH = '/api/google-sheets/export';

describe('Google Sheets export', () => {
  it('links to the new sheet', async () => {
    setRole('owner');
    const { post } = mockApi({}, { [PATH]: { url: 'https://docs.google.com/spreadsheets/d/abc/edit', rows: 12 } });
    const node = await render(<GoogleSheetsExport />);
    await click(button(node, 'Export inventory'));
    expect(post).toHaveBeenCalledWith(PATH, { list: 'inventory' });
    expect(node.textContent).toContain('12 rows exported');
    expect(node.querySelector('a')?.getAttribute('href')).toBe('https://docs.google.com/spreadsheets/d/abc/edit');
  });

  it('shows why an export failed and offers no link', async () => {
    setRole('owner');
    mockApi({}, { [PATH]: new Error('Google is not connected.') });
    const node = await render(<GoogleSheetsExport />);
    await click(button(node, 'Export customers'));
    expect(node.textContent).toContain('Google is not connected.');
    expect(node.querySelector('a')).toBeNull();
  });

  it('is hidden from roles that cannot export', async () => {
    setRole('sales_rep');
    expect((await render(<GoogleSheetsExport />)).textContent).toBe('');
  });
});
