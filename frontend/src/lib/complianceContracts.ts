/** Backend list endpoints return named envelopes, never untyped arrays.
 * Reject malformed responses rather than silently presenting no obligations.
 */ 
export function complianceList<T>(value: unknown, key: string): T[] {
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    throw new Error('Compliance ' + key + ' source returned an invalid response');
  }
  const envelope = value as Record<string, unknown>;
  const rows = envelope[key];
  if (!Array.isArray(rows) || typeof envelope.count !== 'number' ||
      envelope.count !== rows.length || rows.some(row => !row || typeof row !== 'object' || Array.isArray(row))) {
    throw new Error('Compliance ' + key + ' source returned an invalid list');
  }
  const valid = rows.every((value: Record<string, unknown>) => {
    const str = (field: string) => typeof value[field] === 'string' && String(value[field]).trim() !== '';
    switch (key) {
      case 'alerts': return str('id') && str('item_name') &&
        ['critical', 'warning', 'info'].includes(String(value.priority)) &&
        typeof value.days_until === 'number' && Number.isFinite(value.days_until);
      case 'deadlines': return str('deadline_type') && str('due_date') &&
        /^\d{4}-\d{2}-\d{2}$/.test(String(value.due_date)) &&
        Number.isFinite(Date.parse(String(value.due_date)));
      case 'licenses': return str('id') && str('state_code') && str('license_type') && str('status');
      case 'brand_registrations': return str('id') && str('product_id') && str('state_code') && str('status');
      case 'federal_permits': return str('id') && str('permit_type') && str('status');
      case 'products': return str('id') && str('sku') && str('name');
      case 'states': return str('state_code');
      case 'colas': return str('id');
      default: return false;
    }
  });
  if (!valid) throw new Error('Compliance ' + key + ' source returned invalid records');
  return rows as T[];
}
