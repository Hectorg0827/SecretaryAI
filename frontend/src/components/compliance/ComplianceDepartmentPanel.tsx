import { useCallback, useEffect, useState } from 'react';
import {
  complianceDepartmentApi as dept,
  type ComplianceCalendar,
  type ExciseDraft,
  type JourneyItem,
  type RulebookList,
  type RulebookRule,
} from '../../lib/complianceDepartmentApi';
import { useAuth } from '../../hooks/useAuth';

type View = 'rulebook' | 'calendar' | 'journey' | 'excise';

const VIEWS: { id: View; label: string }[] = [
  { id: 'rulebook', label: 'Rulebook' },
  { id: 'calendar', label: 'Calendar' },
  { id: 'journey', label: 'Product journey' },
  { id: 'excise', label: 'Excise drafts' },
];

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
        onClick={() => void submit()} className="px-3 py-1 bg-gray-900 text-white rounded disabled:opacity-50">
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
          {['US', 'US-NY', 'US-NJ', 'US-FL'].map((code) => <option key={code} value={code}>{code}</option>)}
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

function CalendarView() {
  const [data, setData] = useState<ComplianceCalendar | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    dept.calendar(120).then(setData).catch((err) => setError(errorText(err)));
  }, []);
  if (error) return <p role="alert" className="text-red-700">{error}</p>;
  if (!data) return <p>Loading...</p>;
  return (
    <div>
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

function JourneyView({ canEdit }: { canEdit: boolean }) {
  const [items, setItems] = useState<JourneyItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [title, setTitle] = useState('');
  const [itemType, setItemType] = useState('cola_application');
  const load = useCallback(() => {
    dept.journey().then((r) => setItems(r.items)).catch((err) => setError(errorText(err)));
  }, []);
  useEffect(() => { load(); }, [load]);

  async function add() {
    try {
      await dept.createJourneyItem({ item_type: itemType, title: title.trim() });
      setTitle('');
      load();
    } catch (err) {
      setError(errorText(err));
    }
  }

  return (
    <div>
      {error && <p role="alert" className="text-red-700">{error}</p>}
      {canEdit && (
        <div className="flex gap-2 mb-3 text-sm">
          <select aria-label="Item type" value={itemType} onChange={(e) => setItemType(e.target.value)} className="border px-2">
            {['ttb_importer_permit', 'state_wholesaler_license', 'fda_facility_registration', 'formula_approval',
              'lab_analysis', 'hemp_coa', 'cola_application', 'cola_waiver', 'label_checklist',
              'brand_registration_intake', 'state_brand_registration'].map((t) => (
              <option key={t} value={t}>{t.replace(/_/g, ' ')}</option>
            ))}
          </select>
          <input aria-label="Title" value={title} onChange={(e) => setTitle(e.target.value)}
            className="border px-2 flex-1" placeholder="e.g. COLA for Brand X 750ml" />
          <button type="button" disabled={title.trim().length < 2} onClick={() => void add()}
            className="px-3 py-1 bg-gray-900 text-white rounded disabled:opacity-50">Add</button>
        </div>
      )}
      {items && items.length === 0 && <p>No licenses, approvals or labels tracked yet.</p>}
      <ul className="divide-y">
        {(items ?? []).map((item) => (
          <li key={item.id} className="py-1 text-sm">
            <span className="text-gray-500 mr-2">{item.stage.replace(/_/g, ' ')}</span>
            <span className="font-medium">{item.title}</span> - {item.status.replace(/_/g, ' ')}
            {item.reminder && (
              <span className="ml-2 text-amber-700">
                {item.reminder.level === 'expired' ? 'expired' : `renew: ${item.reminder.days_left} days left`}
              </span>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

function ExciseView() {
  const [drafts, setDrafts] = useState<ExciseDraft[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    dept.excisedrafts().then((r) => setDrafts(r.drafts)).catch((err) => setError(errorText(err)));
  }, []);
  if (error) return <p role="alert" className="text-red-700">{error}</p>;
  return (
    <div>
      <p className="text-sm text-gray-600 mb-2">
        Drafts are for review only. Lion BI never files them. Tax is only calculated with rates a person verified.
      </p>
      {drafts && drafts.length === 0 && <p>No excise drafts yet.</p>}
      <ul className="divide-y">
        {(drafts ?? []).map((d) => (
          <li key={d.id} className="py-1 text-sm">
            {d.jurisdiction_code} {d.period_start} to {d.period_end} - {d.status.replace(/_/g, ' ')}
            {d.blockers.length > 0
              ? <span className="ml-2 text-amber-700">{d.blockers.length} line(s) need a verified rate</span>
              : <span className="ml-2">tax due {d.grand_total_tax_due}</span>}
          </li>
        ))}
      </ul>
    </div>
  );
}

export function ComplianceDepartmentPanel() {
  const { hasPermission } = useAuth();
  const [view, setView] = useState<View>('rulebook');
  return (
    <div className="p-4">
      <div className="flex gap-2 mb-4" role="tablist">
        {VIEWS.map((v) => (
          <button key={v.id} type="button" role="tab" aria-selected={view === v.id}
            onClick={() => setView(v.id)}
            className={`px-3 py-1 rounded text-sm ${view === v.id ? 'bg-gray-900 text-white' : 'bg-gray-100'}`}>
            {v.label}
          </button>
        ))}
      </div>
      {view === 'rulebook' && <RulebookView canVerify={hasPermission('approve_actions')} />}
      {view === 'calendar' && <CalendarView />}
      {view === 'journey' && <JourneyView canEdit={hasPermission('manage_compliance')} />}
      {view === 'excise' && <ExciseView />}
    </div>
  );
}
