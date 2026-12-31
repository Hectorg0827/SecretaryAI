import { useEffect, useMemo, useRef, useState } from 'react';
import { formatCurrency, formatDate, formatNumber, tl, type Lang } from '../../lib/i18n';
import { kindOf, type Cell, type ReportResult, type Words } from '../../lib/reportStudio';

const CHART_ROWS = 10;

export function show(lang: Lang, column: string, value: Cell, currency: string | null, words: Words, whole = false): string {
  if (value == null || value === '') return '—';
  const kind = kindOf(column);
  if (kind === 'text') return words[`status.${value}`] ?? String(value);
  const n = Number(value);
  if (kind === 'percent') return `${formatNumber(lang, n, { maximumFractionDigits: 1 })}%`;
  if (kind === 'count') return formatNumber(lang, n, { maximumFractionDigits: 2 });
  const digits = whole ? { maximumFractionDigits: 0 } : { minimumFractionDigits: 2, maximumFractionDigits: 2 };
  return currency ? formatCurrency(lang, n, currency, digits) : formatNumber(lang, n, digits);
}

function sorted(rows: Cell[][], at: number, down: boolean, text: boolean): Cell[][] {
  const way = down ? -1 : 1;
  return [...rows].sort((a, b) => {
    const x = a[at], y = b[at];
    if (x == null || y == null) return x == null ? (y == null ? 0 : 1) : -1; // blanks last, either way
    return way * (text ? String(x).localeCompare(String(y)) : Number(x) - Number(y));
  });
}

export function ReportView({ result, words, lang, title, actions }: {
  result: ReportResult; words: Words; lang: Lang; title: string; actions: React.ReactNode;
}) {
  const { columns, currency, total } = result;
  const top = useRef<HTMLElement>(null);
  useEffect(() => { top.current?.scrollIntoView?.({ block: 'start' }); }, []);
  const [sort, setSort] = useState<{ at: number; down: boolean } | null>(null);
  const [charted, setCharted] = useState<number | null>(null);
  const rows = useMemo(() => sort ? sorted(result.rows, sort.at, sort.down, sort.at === 0 || kindOf(columns[sort.at]) === 'text') : result.rows,
    [result.rows, sort, columns]);
  // Bars compare amounts; a percentage or a word has no length worth drawing.
  const drawable = columns.map((c, i) => i).filter((i) => i > 0 && ['money', 'count'].includes(kindOf(columns[i])) && result.rows.some((r) => r[i] != null));
  const at = charted ?? drawable[0];
  const bars = at === undefined ? [] : [...result.rows].filter((r) => r[at] != null && Number(r[at]) !== 0)
    .sort((a, b) => Math.abs(Number(b[at])) - Math.abs(Number(a[at]))).slice(0, CHART_ROWS);
  const max = Math.max(...bars.map((r) => Math.abs(Number(r[at]))), 1);
  const tiles = total ? columns.map((c, i) => [c, total[i]] as const).slice(1).filter(([, v]) => v != null).slice(0, 5) : [];
  const day = (value: string) => formatDate(lang, value);
  const cell = (c: string, i: number) => i === 0 || kindOf(c) === 'text' ? 'studio__text' : undefined;

  return <section ref={top} className="studio__result" aria-label={title}>
    <div className="studio__resulthead">
      <div>
        <h2>{title}</h2>
        <p>{result.start && result.end ? `${day(result.start)} – ${day(result.end)}` : tl('As things are now', 'Situación actual')}
          {' · '}{tl('Read from QuickBooks', 'Leído de QuickBooks')} {formatDate(lang, result.read_at, { hour: 'numeric', minute: '2-digit' })}
          {result.own_customers && ` · ${tl('Your customers only', 'Solo sus clientes')}`}</p>
      </div>
      {actions}
    </div>
    {!result.rows.length ? <p className="studio__empty">{tl('Nothing to show for these choices.', 'No hay nada que mostrar con estas opciones.')}</p> : <>
      {tiles.length > 0 && <div className="studio__totals">
        {tiles.map(([c, v]) => <div key={c}>{words[c]}<strong>{show(lang, c, v, currency, words, true)}</strong></div>)}
      </div>}
      {bars.length > 1 && <div>
        <div className="studio__resulthead" style={{ marginBottom: 12 }}>
          <h2 style={{ fontSize: 18 }}>{result.rows.length > CHART_ROWS ? tl(`Biggest ${bars.length}`, `Los ${bars.length} mayores`) : words[columns[at]]}</h2>
          {drawable.length > 1 && <div className="studio__chips" role="group" aria-label={tl('What the bars show', 'Qué muestran las barras')}>
            {drawable.map((i) => <button key={i} type="button" className="studio__chip" aria-pressed={i === at} onClick={() => setCharted(i)}>{words[columns[i]]}</button>)}
          </div>}
        </div>
        <ul className="studio__chart">
          {bars.map((r, i) => <li key={i} title={`${r[0]}: ${show(lang, columns[at], r[at], currency, words)}`}>
            <span>{r[0]}</span>
            <span aria-hidden="true"><i className={Number(r[at]) < 0 ? 'studio__down' : undefined} style={{ width: `${Math.max(Math.abs(Number(r[at])) / max * 100, 1)}%` }} /></span>
            <strong>{show(lang, columns[at], r[at], currency, words, Math.abs(Number(r[at])) >= 1000)}</strong>
          </li>)}
        </ul>
      </div>}
      <div className="studio__tablewrap" role="region" aria-label={tl('All rows', 'Todas las filas')} tabIndex={0}>
        <table>
          <thead><tr>{columns.map((c, i) => {
            const on = sort?.at === i;
            return <th key={c} scope="col" className={cell(c, i)} aria-sort={on ? (sort.down ? 'descending' : 'ascending') : undefined}>
              <button type="button" onClick={() => setSort({ at: i, down: on ? !sort.down : i > 0 && kindOf(c) !== 'text' })}>
                {words[c]}{on ? (sort.down ? ' ↓' : ' ↑') : ''}</button></th>;
          })}</tr></thead>
          <tbody>{rows.map((r, i) => <tr key={i}>{r.map((v, j) => {
            const text = j === 0 ? String(v ?? '—') : show(lang, columns[j], v, currency, words);
            return <td key={j} title={j === 0 ? text : undefined}
              className={cell(columns[j], j) ?? (Number(v) < 0 ? 'studio__minus' : undefined)}>{text}</td>;
          })}</tr>)}</tbody>
          {total && <tfoot><tr>{total.map((v, j) => j === 0 ? <th key={j} scope="row">{tl('Total', 'Total')}</th>
            : <td key={j}>{show(lang, columns[j], v, currency, words)}</td>)}</tr></tfoot>}
        </table>
      </div>
    </>}
    <ul className="studio__notes">
      {result.notes.map((n) => <li key={n.code}>{(words[`note.${n.code}`] ?? '').replace('{n}', formatNumber(lang, n.count))}</li>)}
      <li>{tl('Not reconciled with your accounting books.', 'Sin conciliar con sus libros contables.')}</li>
    </ul>
  </section>;
}
