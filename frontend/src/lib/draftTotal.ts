/**
 * The total saved on a purchase order draft, or null when it has none.
 * A missing or unreadable total is unknown, never zero.
 */
export function draftTotal(content: Record<string, unknown>): number | null {
  const raw = content.subtotal;
  if (typeof raw !== 'number' && (typeof raw !== 'string' || !raw.trim())) return null;
  const total = Number(raw);
  return Number.isFinite(total) ? total : null;
}
