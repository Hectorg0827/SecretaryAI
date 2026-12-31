/**
 * A due date is a calendar day where the person is, not a moment in UTC.
 * Reading "2026-12-24" with new Date() gives the evening of the 23rd in New York.
 */
export function calendarDay(value?: string | null): Date | null {
  if (!value) return null;
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  const date = match ? new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3])) : new Date(value);
  if (Number.isNaN(date.getTime())) return null;
  return new Date(date.getFullYear(), date.getMonth(), date.getDate());
}

/** Whole days from today: negative is late, 0 is today. Null when there is no date. */
export function daysFromToday(value?: string | null, now = new Date()): number | null {
  const day = calendarDay(value);
  if (!day) return null;
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  return Math.round((day.getTime() - today.getTime()) / 86_400_000);
}

/** Late only once the due day has ended. */
export const isOverdue = (value?: string | null) => (daysFromToday(value) ?? 0) < 0;
export const isToday = (value?: string | null) => daysFromToday(value) === 0;
export const isThisWeek = (value?: string | null) => {
  const days = daysFromToday(value);
  return days !== null && days > 0 && days <= 7;
};
