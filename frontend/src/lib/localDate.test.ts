import { afterEach, describe, expect, it } from 'vitest';
import { localIsoDate } from './localDate';

const zone = process.env.TZ;
afterEach(() => { if (zone === undefined) delete process.env.TZ; else process.env.TZ = zone; });

describe('localIsoDate', () => {
  it('stays on the New York day in the evening, when UTC is already tomorrow', () => {
    process.env.TZ = 'America/New_York';
    const evening = new Date('2026-12-29T01:50:00Z'); // 8:50 PM on December 28
    expect(evening.toISOString().slice(0, 10)).toBe('2026-12-29');
    expect(localIsoDate(evening)).toBe('2026-12-28');
  });

  it('never gives a day the server would refuse as the future', () => {
    process.env.TZ = 'Asia/Tokyo';
    expect(localIsoDate(new Date('2026-12-28T18:00:00Z'))).toBe('2026-12-28'); // already the 29th in Tokyo
  });
});
