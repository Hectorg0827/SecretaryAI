/**
 * YYYY-MM-DD on the person's own calendar, for date fields and report periods.
 * East of UTC the local day can be ahead of the server's, which refuses future
 * dates, so the earlier of the two is used.
 */
export function localIsoDate(d: Date): string {
  const two = (n: number) => String(n).padStart(2, '0');
  const local = `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`;
  const utc = d.toISOString().slice(0, 10);
  return local < utc ? local : utc;
}
