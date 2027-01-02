import { useEffect, useState } from 'react';
import { tl, useT } from '../../lib/i18n';
import { localIsoDate } from '../../lib/localDate';
import { datesText, PAST, periodName, periodProblem, rangeOf, type Period, type PeriodId } from '../../lib/period';

const box = 'min-h-10 rounded-lg border border-slate-300 bg-white px-2.5 text-sm text-slate-900 focus-visible:outline-2 focus-visible:outline-blue-600';

/** The same period list on every screen. Dates can be typed when "Choose dates" is picked. */
export function PeriodPicker({ value, onChange, options = PAST, earliest }: {
  value: Period; onChange: (next: Period) => void; options?: readonly PeriodId[]; earliest?: string;
}) {
  const { lang } = useT();
  const [dates, setDates] = useState({ start: value.start, end: value.end });
  useEffect(() => setDates({ start: value.start, end: value.end }), [value.start, value.end]);
  const today = localIsoDate(new Date());
  const problem = value.id === 'custom' ? periodProblem(dates) : null;
  const type = (next: { start: string; end: string }) => {
    setDates(next);
    if (!periodProblem(next)) onChange({ id: 'custom', ...next });
  };
  return <div className="flex flex-wrap items-center gap-2 text-sm text-slate-700">
    <select aria-label={tl('Period', 'Período')} value={value.id} className={`${box} font-medium`} onChange={(e) => {
      const id = e.target.value as PeriodId;
      const past = value.end > today ? rangeOf('mtd') : [value.start, value.end];
      const [start, end] = id === 'custom' ? past : rangeOf(id);
      onChange({ id, start, end });
    }}>
      {options.map((id) => <option key={id} value={id}>{periodName(id)}</option>)}
    </select>
    {value.id === 'custom' ? <>
      <label className="flex items-center gap-1.5">{tl('From', 'Desde')} <input aria-label={tl('From', 'Desde')} type="date" className={box} min={earliest} max={today} value={dates.start} onChange={(e) => type({ ...dates, start: e.target.value })} /></label>
      <label className="flex items-center gap-1.5">{tl('To', 'Hasta')} <input aria-label={tl('To', 'Hasta')} type="date" className={box} min={earliest} max={today} value={dates.end} onChange={(e) => type({ ...dates, end: e.target.value })} /></label>
      {problem && <span role="alert" className="text-red-800">{problem}</span>}
    </> : <span className="text-slate-600">{datesText(value, lang)}</span>}
  </div>;
}
