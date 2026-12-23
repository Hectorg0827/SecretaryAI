/** True when the server refused because this company has not connected QuickBooks. */
export function isQuickBooksNotConnected(error: unknown): boolean {
  return (error as { code?: unknown } | null)?.code === 'quickbooks_not_connected';
}
