import { expect, it } from 'vitest';
import { calendarDay, daysFromToday } from './calendarDay';
import { formatDate } from './i18n';

it('keeps a due date on its own day, whatever the time zone', () => {
  expect(calendarDay('2026-12-24')?.getDate()).toBe(24);
  expect(formatDate('en', '2026-12-24', { day: 'numeric' })).toBe('24');
  const lateEvening = new Date(2026, 11, 24, 23, 30);
  expect(daysFromToday('2026-12-24', lateEvening)).toBe(0); // due today is not late yet
  expect(daysFromToday('2026-12-23', lateEvening)).toBe(-1);
  expect(daysFromToday(null)).toBeNull();
});
