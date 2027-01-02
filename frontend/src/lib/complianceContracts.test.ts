import { describe, expect, it } from 'vitest';
import { complianceList } from './complianceContracts';

describe('live compliance API list contracts', () => {
  it.each(['alerts', 'deadlines', 'licenses', 'brand_registrations', 'federal_permits', 'products', 'states', 'colas'])(
    'unwraps the actual backend envelope for %s', (key) => {
      expect(complianceList({count: 0, [key]: []}, key)).toEqual([]);
      expect(() => complianceList([], key)).toThrow();
      expect(() => complianceList({count: 0}, key)).toThrow();
      expect(() => complianceList({count: 1, [key]: []}, key)).toThrow();
      expect(() => complianceList({count: 1, [key]: [null]}, key)).toThrow();
      expect(() => complianceList({count: 1, [key]: [{}]}, key)).toThrow();
    });
  it('preserves a populated alerts list from the backend', () => {
    const alert = {id: 'a1', item_name: 'Permit', priority: 'warning', days_until: 20};
    expect(complianceList({count: 1, alerts: [alert]}, 'alerts')).toEqual([alert]);
    expect(() => complianceList({count: 1, alerts: [{...alert, priority: 'unknown'}]}, 'alerts')).toThrow();
  });
  it('uses the correctly named fields for nonempty deadlines and registry responses', () => {
    const cases = {
      deadlines: {deadline_type:'excise', due_date:'2027-01-20'},
      licenses: {id:'l', state_code:'NY', license_type:'wholesale', status:'active'},
      brand_registrations: {id:'b', product_id:'p', state_code:'NY', status:'active'},
      federal_permits: {id:'f', permit_type:'importer', status:'active'},
    };
    for (const [key, row] of Object.entries(cases)) expect(complianceList({count: 1, [key]: [row]}, key)).toEqual([row]);
  });
});
