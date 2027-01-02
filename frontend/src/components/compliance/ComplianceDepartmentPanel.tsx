import { useCallback, useEffect, useState } from 'react';
import {
  complianceDepartmentApi as dept,
  type ComplianceCalendar,
  type RulebookList,
  type RulebookRule,
} from '../../lib/complianceDepartmentApi';
import { useAuth } from '../../hooks/useAuth';
import { tl } from '../../lib/i18n';
import { GiftCheck } from './GiftCheck';
import { NewProducts } from './NewProducts';
import { RulesToConfirm } from './RulesToConfirm';
import { TaxReports } from './TaxReports';
import { Tracker } from './Tracker';

export type ComplianceDepartmentView = 'confirm' | 'taxes' | 'new' | 'journey' | 'calendar' | 'gifts' | 'rulebook';

const views = (): { id: ComplianceDepartmentView; label: string }[] => [
  { id: 'confirm', label: tl('Rules to confirm', 'Reglas por confirmar') },
  { id: 'taxes', label: tl('Tax reports', 'Reportes de impuestos') },
  { id: 'new', label: tl('New products', 'Productos nuevos') },
  { id: 'journey', label: tl('Tracker', 'Seguimiento') },
  { id: 'calendar', label: tl('Calendar', 'Calendario') },
  { id: 'gifts', label: tl('Gifts & discounts', 'Regalos y descuentos') },
  { id: 'rulebook', label: tl('All rules', 'Todas las reglas') },
];

const STATE_CODES = ('AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD '
  + 'TN TX UT VT VA WA WV WI WY DC').split(' ');

function errorText(err: unknown): string {
  return err instanceof Error ? err.message : 'Could not load this information';
}

function StatusPill({ rule }: { rule: RulebookRule }) {
  const label = rule.usable_as_fact ? 'Verified' : rule.effective_status === 'verified_stale'
    ? 'Re-check needed' : rule.effective_status === 'needs_source' ? 'Needs source' : 'Not confirmed';
  const tone = rule.usable_as_fact ? 'bg-green-100 text-green-800' : 'bg-amber-100 text-amber-800';
  return <span data-testid="rule-status" className={`text-xs px-2 py-0.5 rounded ${tone}`}>{label}</span>;
}

function VerifyForm({ rule, onDone }: { rule: RulebookRule; onDone: () => void }) {
  const [url, setUrl] = useState(rule.source_url ?? '');
  const [value, setValue] = useState(rule.value_decimal ?? '');
  const [note, setNote] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      await dept.verifyRule(rule.id, {
        source_url: url.trim(), note: note.trim(),
        ...(rule.value_unit ? { value_decimal: value.trim() } : {}),
      });
      onDone();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="mt-2 p-2 border rounded bg-gray-50 text-sm space-y-1">
      <p>Open the official page, check the value, then confirm here.</p>
      <input aria-label="Official link" className="w-full border px-2 py-1" value={url}
        onChange={(e) => setUrl(e.target.value)} placeholder="https://..." />
      {rule.value_unit && (
        <input aria-label="Confirmed value" className="w-full border px-2 py-1" value={value}
          onChange={(e) => setValue(e.target.value)} placeholder={`Value (${rule.value_unit})`} />
      )}
      <input aria-label="What you checked" className="w-full border px-2 py-1" value={note}
        onChange={(e) => setNote(e.target.value)} placeholder="What you checked (at least 10 characters)" />
      {error && <p role="alert" className="text-red-700">{error}</p>}
      <button type="button" disabled={busy || note.trim().length < 10 || !url.startsWith('https://')}
        onClick={() => void submit()} className="px-3 py-1 bg-blue-600 text-white rounded disabled:opacity-50">
        I checked the official source - mark verified
      </button>
    </div>
  );
}

function RulebookView({ canVerify }: { canVerify: boolean }) {
  const [jurisdiction, setJurisdiction] = useState('US-NY');
  const [data, setData] = useState<RulebookList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [openId, setOpenId] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      setData(await dept.listRules(jurisdiction));
    } catch (err) {
      setData(null);
      setError(errorText(err));
    }
  }, [jurisdiction]);

  useEffect(() => { void load(); }, [load]);

  return (
    <div>
      <label className="text-sm">Place{' '}
        <select aria-label="Jurisdiction" value={jurisdiction} onChange={(e) => setJurisdiction(e.target.value)}
          className="border px-2 py-1">
          {['US', ...STATE_CODES.map((c) => `US-${c}`)].map((code) => <option key={code} value={code}>{code}</option>)}
        </select>
      </label>
      {error && <p role="alert" className="text-red-700 mt-2">{error}</p>}
      {data && (
        <>
          <p className="text-sm text-gray-600 mt-2">{data.notice}</p>
          <ul className="mt-2 divide-y">
            {data.rules.map((rule) => (
              <li key={rule.id} className="py-2">
                <div className="flex items-center gap-2">
                  <StatusPill rule={rule} />
                  <span className="font-medium">{rule.title}</span>
                  <span className="text-sm text-gray-600">
                    {rule.value_decimal ? `${rule.value_decimal} ${rule.value_unit ?? ''}` : rule.value_text ?? 'no value'}
                  </span>
                  {rule.source_url && (
                    <a className="text-sm underline" href={rule.source_url} target="_blank" rel="noreferrer noopener">
                      official link
                    </a>
                  )}
                  {canVerify && !rule.usable_as_fact && rule.status !== 'retired' && (
                    <button type="button" className="ml-auto text-sm underline"
                      onClick={() => setOpenId(openId === rule.id ? null : rule.id)}>Verify</button>
                  )}
                </div>
                {openId === rule.id && (
                  <VerifyForm rule={rule} onDone={() => { setOpenId(null); void load(); }} />
                )}
              </li>
            ))}
          </ul>
        </>
      )}
    </div>
  );
}

function CalendarView({ canEdit }: { canEdit: boolean }) {
  const [data, setData] = useState<ComplianceCalendar | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [title, setTitle] = useState('');
  const [day, setDay] = useState('');
  const load = useCallback(() => { dept.calendar(120).then(setData).catch((err) => setError(errorText(err))); }, []);
  useEffect(load, [load]);
  const add = () => {
    dept.addCalendarEntry({ title: title.trim(), due_on: day }).then(() => { setTitle(''); setDay(''); load(); })
      .catch((err) => setError(errorText(err)));
  };
  if (error) return <p role="alert" className="text-red-700">{error}</p>;
  if (!data) return <p>Loading...</p>;
  return (
    <div>
      {canEdit && (
        <div className="mb-4 flex flex-wrap items-end gap-2 text-sm">
          <input aria-label={tl('What is due', 'Qué vence')} placeholder={tl('What is due', 'Qué vence')} maxLength={200} value={title}
            onChange={(e) => setTitle(e.target.value)} className="min-w-48 flex-1 rounded-lg border border-slate-300 px-3 py-2" />
          <input aria-label={tl('Date', 'Fecha')} type="date" value={day} onChange={(e) => setDay(e.target.value)} className="rounded-lg border border-slate-300 px-3 py-2" />
          <button type="button" disabled={title.trim().length < 2 || !day} onClick={add}
            className="rounded-lg bg-blue-600 px-3 py-2 font-medium text-white disabled:opacity-50">{tl('Add date', 'Agregar fecha')}</button>
        </div>
      )}
      {data.entries.length === 0 && <p>No dated items in the next 120 days.</p>}
      <ul className="divide-y">
        {data.entries.map((e, i) => (
          <li key={`${e.date}-${i}`} className="py-1 text-sm">
            <span className="font-mono mr-2">{e.date}</span>{e.title}
            {e.verified_deadline && <span className="ml-2 text-green-700">(verified deadline)</span>}
          </li>
        ))}
      </ul>
      {data.needs_confirmation.length > 0 && (
        <div className="mt-3">
          <h4 className="font-medium">Needs a person to confirm</h4>
          <ul className="text-sm list-disc ml-5">
            {data.needs_confirmation.map((n, i) => (
              <li key={i}>{n.title}{n.source_url && (
                <> - <a className="underline" href={n.source_url} target="_blank" rel="noreferrer noopener">official link</a></>
              )}</li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

export function ComplianceDepartmentPanel({ initialView = 'confirm' }: { initialView?: ComplianceDepartmentView } = {}) {
  const { hasPermission } = useAuth();
  const [view, setView] = useState<ComplianceDepartmentView>(initialView);
  const canApprove = hasPermission('approve_actions');
  const canEdit = hasPermission('manage_compliance');
  return (
    <div className="p-4 sm:p-6">
      <div className="mb-5 flex flex-wrap gap-2" role="tablist">
        {views().map((v) => (
          <button key={v.id} type="button" role="tab" aria-selected={view === v.id}
            onClick={() => setView(v.id)}
            className={`rounded-lg px-3 py-1.5 text-sm ${view === v.id ? 'bg-blue-600 text-white' : 'bg-slate-100 text-slate-700'}`}>
            {v.label}
          </button>
        ))}
      </div>
      {view === 'confirm' && <RulesToConfirm canApprove={canApprove} />}
      {view === 'taxes' && <TaxReports canApprove={canApprove} canEdit={canEdit} />}
      {view === 'new' && <NewProducts canEdit={canEdit} />}
      {view === 'journey' && <Tracker canEdit={canEdit} />}
      {view === 'calendar' && <CalendarView canEdit={canEdit} />}
      {view === 'gifts' && <GiftCheck />}
      {view === 'rulebook' && <RulebookView canVerify={canApprove} />}
    </div>
  );
}
